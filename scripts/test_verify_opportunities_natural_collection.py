"""Offline TEST records only. No SDK, network, service, actual profile or database."""

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "natural_collection_witness",
    Path(__file__).with_name("verify_opportunities_natural_collection.py"),
)
witness = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(witness)
relay = witness.load_module(
    "natural_collection_test_relay", Path(__file__).with_name("efinance_monitor_relay.py")
)
TIME = datetime(2026, 12, 8, tzinfo=UTC)
SYMBOLS = [*relay.SYMBOLS, "1.601288", "1.601398", "1.601988", "1.601668", "1.600900"]


def journal(*, restriction="none", alter=None, later=False):
    unsigned = {
        "contract": "monitor-source-cadence-binding/v1",
        "profile_root": "TEST-owned-profile",
        "provider": "tencent",
        "symbols": relay.SYMBOLS,
    }
    binding = unsigned | {"source_key": witness.sha(relay.encode(unsigned))}
    records = [
        (0, "0" * 32, "activation", {"not_before": (TIME + timedelta(seconds=300)).isoformat()}),
        (
            300,
            "0" * 32,
            "attempt",
            {"attempt_id": "1" * 32, "not_before": (TIME + timedelta(seconds=600)).isoformat()},
        ),
    ]
    if restriction != "pending":
        records.append(
            (
                300,
                "0" * 32,
                "restriction",
                {
                    "attempt_id": "1" * 32,
                    "restriction": restriction,
                    "http_status": {"none": 200, "denied": 403, "rate_limited": 429}[restriction],
                    "not_before": (TIME + timedelta(seconds=1200)).isoformat()
                    if restriction == "rate_limited"
                    else None,
                },
            )
        )
    records += [
        (
            400,
            "2" * 32,
            "activation",
            {
                "contract": "monitor-source-cadence-record/v2",
                "requested_symbols": relay.SYMBOLS,
                "not_before": (
                    TIME + timedelta(seconds=1200 if restriction == "rate_limited" else 700)
                ).isoformat(),
            },
        ),
        (
            700,
            "2" * 32,
            "attempt",
            {
                "contract": "monitor-source-cadence-record/v2",
                "requested_symbols": SYMBOLS,
                "attempt_id": "3" * 32,
                "not_before": (TIME + timedelta(seconds=1000)).isoformat(),
            },
        ),
        (
            700,
            "2" * 32,
            "restriction",
            {"attempt_id": "3" * 32, "restriction": "none", "http_status": 200, "not_before": None},
        ),
    ]
    if later:
        records += [
            (
                1000,
                "2" * 32,
                "attempt",
                {
                    "contract": "monitor-source-cadence-record/v2",
                    "requested_symbols": SYMBOLS,
                    "attempt_id": "4" * 32,
                    "not_before": (TIME + timedelta(seconds=1300)).isoformat(),
                },
            ),
            (
                1000,
                "2" * 32,
                "restriction",
                {
                    "attempt_id": "4" * 32,
                    "restriction": "none",
                    "http_status": 200,
                    "not_before": None,
                },
            ),
        ]
    lines, tail = [], None
    for index, (seconds, epoch, kind, extra) in enumerate(records):
        record = {
            "contract": "monitor-source-cadence-record/v1",
            "source_key": binding["source_key"],
            "sequence": index,
            "previous_sha256": tail,
            "kind": kind,
            "epoch": epoch,
            "recorded_at": (TIME + timedelta(seconds=seconds)).isoformat(),
            "monotonic_ns": str((seconds if epoch == "0" * 32 else seconds - 400) * 10**9),
            **extra,
        }
        if alter:
            alter(record)
        raw = relay.encode(record)
        lines.append(raw + b"\n")
        tail = witness.sha(raw)
    prefix = lines[0]
    return b"".join(lines), binding, prefix


def replay(raw, binding, prefix):
    return witness.replay_cadence(
        relay, raw, binding, prefix_bytes=len(prefix), prefix_sha256=witness.sha(prefix)
    )


def test_complete_legacy_and_v2_prefix_replay_is_read_only_and_preserves_legal_old_append():
    raw, binding, prefix = journal()
    state, records, head = replay(raw, binding, prefix)
    assert state.pending is None and state.blocked is False
    assert len(records) == 6 and head["journal_bytes"] == len(raw)
    assert records[1][1]["kind"] == "attempt"  # Legal old-generation append after the R prefix.
    assert records[4][1]["requested_symbols"] == SYMBOLS
    assert raw.startswith(prefix)
    assert head["record_sha256"] == witness.sha(raw.splitlines()[-1])


@pytest.mark.parametrize("restriction", ["denied", "rate_limited", "pending"])
def test_new_activation_cannot_wipe_legacy_denial_retry_or_unknown_attempt(restriction):
    raw, binding, prefix = journal(restriction=restriction)
    with pytest.raises(relay.RelayRejected):
        replay(raw, binding, prefix)


@pytest.mark.parametrize("change", ["cooldown", "monotonic", "symbols", "downgrade", "chain"])
def test_false_natural_attempt_is_rejected_even_with_internally_rehashed_lines(change):
    def alter(record):
        if record["epoch"] == "2" * 32 and record["kind"] == "attempt":
            if change == "cooldown":
                record["recorded_at"] = (TIME + timedelta(seconds=699)).isoformat()
            elif change == "monotonic":
                record["monotonic_ns"] = str(299 * 10**9)
            elif change == "symbols":
                record["requested_symbols"] = [*SYMBOLS, "1.600000"]
            elif change == "downgrade":
                record["contract"] = "monitor-source-cadence-record/v1"
            else:
                record["previous_sha256"] = "f" * 64

    raw, binding, prefix = journal(alter=alter)
    with pytest.raises(relay.RelayRejected):
        replay(raw, binding, prefix)


def test_torn_journal_or_wrong_original_prefix_never_becomes_a_new_success():
    raw, binding, prefix = journal()
    with pytest.raises(ValueError):
        replay(raw[:-1], binding, prefix)
    with pytest.raises(ValueError):
        witness.replay_cadence(
            relay, raw, binding, prefix_bytes=len(prefix), prefix_sha256="f" * 64
        )


def test_raw_quotation_identity_and_decimal_clock_are_separate_from_market_admission():
    rows = []
    for secid in SYMBOLS:
        fields = [""] * 88
        fields[:5] = ["1", "TEST fixture", secid[2:], "1.23400", "1.23000"]
        fields[30] = "20261208123000"
        rows.append(f'v_sh{secid[2:]}="' + "~".join(fields) + '";')
    raw = "\n".join(rows).encode("gb18030")
    quotes = witness.raw_quotes(relay, raw, SYMBOLS)
    assert len(quotes) == 7 and quotes[0]["price"] == "1.23400"
    assert quotes[0]["quote_at"] == "2026-12-08T04:30:00+00:00"
    with pytest.raises(relay.RelayRejected, match="CLOCK_INVALID"):
        relay.admit_tencent_body(raw, datetime(2026, 12, 8, 4, 30, 1, tzinfo=UTC), SYMBOLS)


def test_api_evidence_match_preserves_timestamp_representations_and_never_infers_rejected_batch():
    quote = {
        "instrument_id": "STOCK:SH.601288",
        "price": "5.100",
        "previous_close": "5.00",
        "quote_at": TIME.isoformat(),
    }
    snapshot = {
        "source_id": relay.TENCENT_SOURCE_ID,
        "last_success_at": (TIME + timedelta(seconds=3)).isoformat(),
        "instruments": [
            {
                "instrument_id": quote["instrument_id"],
                "last_price": None,
                "last_known_quote": {
                    "price": "5.100",
                    "previous_close": "5.00",
                    "quote_at": TIME.isoformat().replace("+00:00", "Z"),
                },
            }
        ],
    }
    assert witness.api_matches(
        relay, snapshot, {"test": True}, [quote], TIME + timedelta(seconds=2)
    )
    assert not witness.api_matches(relay, snapshot, None, [quote], TIME + timedelta(seconds=2))
    snapshot["instruments"][0]["last_known_quote"]["price"] = "5.101"
    assert not witness.api_matches(
        relay, snapshot, {"test": True}, [quote], TIME + timedelta(seconds=2)
    )


def test_cli_default_is_inert_without_reading_input_or_creating_artifacts(tmp_path, capsys):
    assert (
        witness.main(
            ["--input", str(tmp_path / "missing"), "--output", str(tmp_path / "not-created")]
        )
        == 0
    )
    assert not (tmp_path / "not-created").exists()
    assert json.loads(capsys.readouterr().out)["status"] == "inert"


@pytest.mark.parametrize("raw", [b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1.5}'])
def test_original_input_is_closed_against_ambiguous_json(raw):
    with pytest.raises(ValueError):
        witness.decode_plan(raw)


def test_later_summary_and_api_are_a_separate_observation_not_fabricated_raw_equality():
    raw, binding, prefix = journal(later=True)
    _, records, _ = replay(raw, binding, prefix)
    launch = {"run_id": "a" * 32, "config_sha256": "b" * 64}
    summary = dict.fromkeys(relay.SUMMARY_KEYS)
    summary.update(
        contract="monitor-relay-summary/v1",
        provider="tencent",
        **launch,
        attempts=3,
        successes=1,
        failures=2,
        last_error_code=None,
        last_http_status=200,
        blocked=False,
        last_attempt_at=(TIME + timedelta(seconds=1000)).isoformat(),
        last_received_at=(TIME + timedelta(seconds=1001)).isoformat(),
        last_success_at=(TIME + timedelta(seconds=1001)).isoformat(),
        failure_layers=[],
    )
    snapshot = {
        "source_id": relay.TENCENT_SOURCE_ID,
        "last_success_at": (TIME + timedelta(seconds=1002)).isoformat(),
        "checked_at": (TIME + timedelta(seconds=1003)).isoformat(),
        "instruments": [
            {"instrument_id": identity} for identity in relay.tencent_selection(SYMBOLS)[1].values()
        ],
    }

    def check(value=summary, body=snapshot, after=700):
        return witness.later_summary_matches(
            relay,
            value,
            body,
            launch=launch,
            symbols=SYMBOLS,
            records=records,
            epoch="2" * 32,
            after_attempt=TIME + timedelta(seconds=after),
        )

    assert check() is True
    assert check(after=1000) is False
    assert check(summary | {"last_error_code": "INTRADAY_SOURCE_CLOCK_INVALID"}) is False
    assert check(body=snapshot | {"instruments": snapshot["instruments"][:2]}) is False
    assert check(body=snapshot | {"last_success_at": TIME.isoformat()}) is False
    with pytest.raises(ValueError):
        check(summary | {"config_sha256": "f" * 64})
