"""Explicit same-store opportunity revisions; import never starts any service.

The original source quota anchor and predecessor evidence are retained. A new
selection is an approved activation, not a new source budget or quote cache.
"""

import hashlib
import re
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from laicai.market import monitor_deployment as deployment
from laicai.market import monitor_runtime as profile
from laicai.market import monitor_static_deployment as static
from laicai.platform import local_control as control

CONTRACT = "monitor-deployment/v4"
KIND = "stock-opportunities"
SCHEMA = "0052_intraday_clock_skew"
RELAY = "monitor-local-quote-relay-config/v3"
DYNAMIC_RELAY = "monitor-local-quote-relay-config/v4"
ANCHOR_SYMBOLS = ["1.600519", "1.510300"]
APPROVED = deployment.APPROVED | {"opportunities"}


def require(value):
    profile.require(value)


def _symbols(value):
    require(type(value) is list and 2 <= len(value) <= 7)
    require(all(type(item) is str for item in value))
    require(value[:2] == ANCHOR_SYMBOLS and len(value) == len(set(value)))
    require(
        all(
            re.fullmatch(
                r"1\.(?:600|601|603|605|688)[0-9]{3}|0\.(?:000|001|002|003|300|301)[0-9]{3}",
                item,
            )
            for item in value[2:]
        )
    )
    return value


def _previous(root, reference, seen=()):
    previous = static._predecessor(root, reference, seen)
    approved = previous.deployment_document["approved"]
    require(approved["schema_revision"] == SCHEMA)
    require(previous.effective_document["relay"].get("provider") == "tencent")
    return previous


def capture_predecessor(root, predecessor_id, predecessor_seal):
    _previous(root, {"deployment_id": predecessor_id, "deployment_sha256": predecessor_seal})
    return static.capture_predecessor(root, predecessor_id, predecessor_seal)


def _relay(previous, value, *, current):
    original = previous.effective_document["relay"]
    profile.admit_relay(value, previous.bootstrap, current=current)
    require(value["contract"] in {RELAY, DYNAMIC_RELAY})
    require(value["provider"] == original["provider"] == "tencent")
    expected = set(original) - {"candidate_selection"}
    if value["contract"] == DYNAMIC_RELAY:
        expected |= {"candidate_selection"}
        require(value["symbols"] == ANCHOR_SYMBOLS)
        _opportunities(value["candidate_selection"], current=False)
    require(set(value) == expected)
    for key in set(original) - {"contract", "script_sha256", "symbols", "candidate_selection"}:
        require(value[key] == original[key])
    _symbols(value["symbols"])
    deployment._hash(value["script_sha256"])


def _opportunities(value, *, current):
    control.closed(value, {"root", "config_sha256"})
    require(type(value["root"]) is str and Path(value["root"]).is_absolute())
    control._unlinked(Path(value["root"]))
    deployment._hash(value["config_sha256"])
    if current:
        from laicai.market.opportunities_runtime import load_configuration

        load_configuration(Path(value["root"]), value["config_sha256"])
    return value


def _current(previous, approved):
    control.closed(approved, APPROVED)
    require(approved["schema_revision"] == SCHEMA == profile.REVISION)
    _relay(previous, approved["relay"], current=True)
    _selection_binding(approved)
    static._current(
        previous.base_document,
        previous.bootstrap,
        {key: approved[key] for key in deployment.APPROVED},
    )
    _opportunities(approved["opportunities"], current=True)


def _selection_binding(approved):
    if approved["relay"]["contract"] == DYNAMIC_RELAY:
        require(approved["relay"]["candidate_selection"] == approved["opportunities"])


def cadence(binding, expected=None):
    """Read an immutable selection prefix without acquiring the producer lease.

    Full restriction replay remains the relay's admission boundary. This proof
    binds the original quota identity and the captured generation's selection;
    later activations may have a different explicit selection.
    """
    directory = control._private(binding.root / "source-cadence")
    value, seal = control._read(directory / "binding.json")
    unsigned = {
        "contract": "monitor-source-cadence-binding/v1",
        "profile_root": str(binding.root),
        "provider": "tencent",
        "symbols": ANCHOR_SYMBOLS,
    }
    source_key = deployment.digest(control.encode(unsigned))
    require(value == unsigned | {"source_key": source_key})
    if expected is not None:
        control.closed(expected, static.CADENCE_KEYS)
        require(seal == deployment._hash(expected["binding_sha256"]))
    path = directory / "journal.jsonl"
    length, sha = static._journal_hash(
        path, None if expected is None else expected["journal_prefix_bytes"]
    )
    if expected is not None:
        require(sha == deployment._hash(expected["journal_prefix_sha256"]))
    tail, sequence, offset, last_activation = None, 0, 0, None
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while offset < length:
            raw = stream.readline(min(2049, length - offset))
            require(raw.endswith(b"\n") and 1 < len(raw) <= 2049)
            record = control.decode(raw[:-1])
            require(type(record) is dict)
            require(record.get("source_key") == source_key)
            require(type(record.get("sequence")) is int and record["sequence"] == sequence)
            require(record.get("previous_sha256") == tail)
            kind, contract = record.get("kind"), record.get("contract")
            common = {
                "contract",
                "source_key",
                "sequence",
                "previous_sha256",
                "kind",
                "epoch",
                "recorded_at",
                "monotonic_ns",
            }
            extra = {
                "activation": {"not_before"},
                "attempt": {"attempt_id", "not_before"},
                "restriction": {"attempt_id", "restriction", "http_status", "not_before"},
                "halt": {"reason"},
            }
            require(kind in extra)
            require(
                contract in {"monitor-source-cadence-record/v1", "monitor-source-cadence-record/v2"}
            )
            if contract == "monitor-source-cadence-record/v2":
                require(kind in {"activation", "attempt"})
                extra[kind] |= {"requested_symbols"}
                _symbols(record["requested_symbols"])
            control.closed(record, common | extra[kind])
            require(type(record["epoch"]) is str and control.ID.fullmatch(record["epoch"]))
            control.clock(record["recorded_at"])
            require(
                type(record["monotonic_ns"]) is str
                and re.fullmatch(r"0|[1-9][0-9]{0,24}", record["monotonic_ns"])
            )
            if kind == "activation":
                control.clock(record["not_before"])
                last_activation = record
            else:
                require(last_activation is not None and record["epoch"] == last_activation["epoch"])
                if kind in {"attempt", "restriction"}:
                    require(
                        type(record["attempt_id"]) is str
                        and control.ID.fullmatch(record["attempt_id"])
                    )
                if kind == "attempt":
                    control.clock(record["not_before"])
                elif kind == "restriction":
                    status = record["http_status"]
                    require(status is None or type(status) is int and 100 <= status <= 599)
                    restriction = record["restriction"]
                    if restriction == "denied":
                        require(status in {401, 403, 407, 451} and record["not_before"] is None)
                    elif restriction == "rate_limited":
                        require(status == 429)
                        control.clock(record["not_before"])
                    else:
                        require(restriction == "none" and status not in {401, 403, 407, 451, 429})
                        require(record["not_before"] is None)
                else:
                    require(record["reason"] == "clock_regression")
            tail_offset = offset
            tail = deployment.digest(raw[:-1])
            digest.update(raw)
            offset += len(raw)
            sequence += 1
    require(offset == length and digest.hexdigest() == sha and last_activation is not None)
    require(last_activation["contract"] == "monitor-source-cadence-record/v2")
    require(last_activation["requested_symbols"] == binding.effective_document["relay"]["symbols"])
    if expected is None:
        require(not any((directory / name).exists() for name in ("record.pending", "head.pending")))
        head, _ = control._read(directory / "head.json")
        require(
            head
            == {
                "contract": "monitor-source-cadence-head/v1",
                "source_key": source_key,
                "sequence": sequence - 1,
                "record_sha256": tail,
                "journal_bytes": length,
                "tail_offset": tail_offset,
            }
        )
    return {"binding_sha256": seal, "journal_prefix_bytes": length, "journal_prefix_sha256": sha}


def prepare_opportunities(
    root,
    predecessor_id,
    predecessor_seal,
    relay,
    static_dir,
    opportunities,
    *,
    review_id,
    review_seal,
    review_note=None,
):
    previous = _previous(
        root, {"deployment_id": predecessor_id, "deployment_sha256": predecessor_seal}
    )
    base_data = deployment._base(root)
    static._same_base(previous, base_data)
    review_ref = {"review_id": review_id, "review_sha256": review_seal}
    review = static._review(previous, review_ref)
    from laicai.platform.runtime_identity import source_fingerprint

    approved = {
        key: deepcopy(previous.deployment_document["approved"][key]) for key in deployment.APPROVED
    }
    approved.update(
        source_sha256=source_fingerprint(),
        relay=deepcopy(relay),
        static_dir=str(Path(static_dir).absolute()),
        static_sha256=profile.static_sha(static_dir),
        opportunities=deepcopy(opportunities),
    )
    _current(previous, approved)
    deployment._review(review_note)
    parent = control._private(previous.root / "deployments")
    output = control._private(parent / uuid4().hex, create=True)
    control._write(
        output / "prepare-intent.json",
        {
            "contract": "monitor-opportunities-deployment-prepare/v1",
            "status": "outcome_unconfirmed",
            "predecessor": static._reference(previous),
            "review": review_ref,
            "created_at": control.now(),
        },
    )
    value = {key: deepcopy(previous.deployment_document[key]) for key in deployment.KEYS}
    value.update(
        contract=CONTRACT,
        kind=KIND,
        deployment_id=output.name,
        created_at=control.now(),
        review_note=review_note,
        predecessor=static._reference(previous),
        approved=approved,
        ports=review["ports"],
        admission={"kind": "opportunities-predecessor", "review": review_ref},
    )
    provisional = deployment.DeploymentBinding(
        previous.root,
        output.name,
        previous.base_document,
        previous.effective_document,
        previous.bootstrap,
        previous.base_seal,
        previous.bootstrap_seal,
        previous.secret_seal,
        "0" * 64,
        value,
    )
    static.normal_predecessor(provisional)
    require(deployment._base(root) == base_data)
    _current(previous, approved)
    seal = control._write(output / "deployment.json", value)
    return deployment.load(root, output.name, expected_seal=seal)


def load(root, deployment_id, *, current=True, expected_seal=None, _seen=()):
    require(type(deployment_id) is str and control.ID.fullmatch(deployment_id))
    require(deployment_id not in _seen and len(_seen) < 16)
    base_data = deployment._base(root)
    root, base, bootstrap, base_seal, bootstrap_seal, secret_seal = base_data
    value, seal = control._read(
        control._private(root / "deployments" / deployment_id) / "deployment.json"
    )
    if expected_seal is not None:
        require(seal == deployment._hash(expected_seal))
    control.closed(value, deployment.KEYS | {"kind", "predecessor"})
    require(value["contract"] == CONTRACT and value["kind"] == KIND)
    require(value["deployment_id"] == deployment_id and value["root"] == str(root))
    require(
        value["profile_id"] == root.name
        and value["owner_sid"] == base["owner_sid"] == profile.windows.current_sid()
    )
    require(
        (value["base_profile_sha256"], value["bootstrap_sha256"], value["secret_sha256"])
        == (base_seal, bootstrap_seal, secret_seal)
    )
    require(
        value["database_identity"] == bootstrap["identity"]
        and value["data_dir"] == bootstrap["data_dir"]
    )
    require(value["base_source_sha256"] == base["source_sha256"])
    require(control.clock(value["created_at"]) <= control.clock(control.now()))
    deployment._review(value["review_note"])
    previous = _previous(root, value["predecessor"], (*_seen, deployment_id))
    static._same_base(previous, base_data)
    approved = control.closed(value["approved"], APPROVED)
    for key in ("python", "schema_revision", "pg_files"):
        require(approved[key] == previous.deployment_document["approved"][key])
    require(approved["schema_revision"] == SCHEMA)
    deployment._hash(approved["source_sha256"])
    deployment._hash(approved["static_sha256"])
    require(type(approved["static_dir"]) is str and Path(approved["static_dir"]).is_absolute())
    control._unlinked(Path(approved["static_dir"]))
    _relay(previous, approved["relay"], current=False)
    _opportunities(approved["opportunities"], current=False)
    _selection_binding(approved)
    require(value["ports"] == deployment._ports(bootstrap, approved["relay"]))
    admission = control.closed(value["admission"], {"kind", "review"})
    require(admission["kind"] == "opportunities-predecessor")
    static._review(previous, admission["review"])
    if current:
        _current(previous, approved)
    effective = deepcopy(previous.effective_document)
    effective.update({key: deepcopy(approved[key]) for key in APPROVED})
    return deployment.DeploymentBinding(
        root,
        deployment_id,
        deepcopy(base),
        effective,
        deepcopy(bootstrap),
        base_seal,
        bootstrap_seal,
        secret_seal,
        seal,
        deepcopy(value),
    )
