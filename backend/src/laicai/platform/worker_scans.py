"""Record calls at the Worker boundary, never infer success of business jobs."""

import logging
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import text

from laicai.platform.scan_records import (
    COVERAGE,
    FINANCIAL,
    MAX_SAFE,
    PROFILE_KEY,
    Profile,
    ScanRecord,
    ScanRecordInvalid,
    decode_profile,
    decode_record,
    encode_profile,
    encode_record,
    metadata_key,
)
from laicai.platform.worker_guard import WorkerRejected, assert_worker_safe

ORDER = (
    "market_collection",
    "fund_distributions",
    "fund_profiles",
    "fund_cash_sources",
    "stock_profiles",
    "stock_daily",
    "corporate_action",
    "account_valuation",
    "account_comparison",
    "decision_window",
    "order_confirmation",
    "backtest",
    "prediction",
    "market_research",
    "registered_observation",
)
_UPSERT = text(
    "INSERT INTO public.platform_metadata (key, value) VALUES (:key, :value) "
    "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
)
_UPDATE = text(
    "UPDATE public.platform_metadata SET value = :value WHERE key = :key "
    "AND value = :previous AND EXISTS (SELECT 1 FROM public.platform_metadata "
    "WHERE key = :profile_key AND value = :profile)"
)
_PREVIOUS = text(
    "SELECT key, value FROM public.platform_metadata WHERE key = ANY(:keys) ORDER BY key FOR UPDATE"
)


def utc_now():
    return datetime.now(UTC)


def policy(profile, component):
    if component == "market_collection" and not profile.market_enabled:
        return "disabled"
    if component == "fund_distributions" and not profile.disclosures_enabled:
        return "disabled"
    if component == "fund_profiles" and not profile.profiles_enabled:
        return "disabled"
    if component == "fund_cash_sources" and not profile.fund_cash_sources_enabled:
        return "disabled"
    if component == "stock_profiles" and not profile.stock_profiles_enabled:
        return "disabled"
    if component == "stock_daily" and not profile.stock_daily_enabled:
        return "disabled"
    if component in FINANCIAL and profile.mode == "research_only":
        return "skipped"
    return "pending"


def _dispatch_errors(result):
    # Only this explicit dispatch-counter contract has failure semantics. Other
    # scalars/dicts, including zero and internally blocked results, say nothing
    # about business success or failure.
    return (
        type(result) is dict
        and set(result) == {"checked", "failed"}
        and all(type(result[key]) is int and 0 <= result[key] <= MAX_SAFE for key in result)
        and result["failed"] <= result["checked"]
        and result["failed"] > 0
    )


def _research_errors(result):
    return (
        type(result) is dict
        and set(result) == {"requeued", "discovery_failed", "registration_failed"}
        and all(type(value) is int and 0 <= value <= MAX_SAFE for value in result.values())
        and (result["discovery_failed"] > 0 or result["registration_failed"] > 0)
    )


class WorkerScans:
    def __init__(
        self,
        engine,
        presence,
        *,
        research_only,
        market_enabled,
        disclosures_enabled,
        profiles_enabled,
        fund_cash_sources_enabled,
        stock_profiles_enabled,
        stock_daily_enabled,
        clock=utc_now,
        run_id=None,
        guard=assert_worker_safe,
    ):
        self.engine = engine
        self.presence = presence
        self.research_only = research_only
        self.market_enabled = market_enabled
        self.disclosures_enabled = disclosures_enabled
        self.profiles_enabled = profiles_enabled
        self.fund_cash_sources_enabled = fund_cash_sources_enabled
        self.stock_profiles_enabled = stock_profiles_enabled
        self.stock_daily_enabled = stock_daily_enabled
        self.clock = clock
        self.guard = guard
        self.run_id = uuid4().hex if run_id is None else run_id
        self.cycle = 0
        self._last_clock = None

    def _now(self):
        try:
            now = self.clock()
            if not isinstance(now, datetime) or now.utcoffset() is None:
                raise ValueError
            now = now.astimezone(UTC)
        except Exception:
            raise WorkerRejected("WORKER_SCAN_CLOCK_INVALID") from None
        if self._last_clock is not None and now < self._last_clock:
            raise WorkerRejected("WORKER_SCAN_CLOCK_REGRESSION")
        self._last_clock = now
        return now

    def _begin(self, profile, records):
        self.presence.assert_owned()
        try:
            with self.engine.begin() as connection:
                stored = dict(
                    connection.execute(
                        _PREVIOUS,
                        {"keys": [PROFILE_KEY, *(metadata_key(key) for key in COVERAGE)]},
                    ).all()
                )
                previous = stored.get(PROFILE_KEY)
                if previous is not None:
                    try:
                        old = decode_profile(previous)
                    except ScanRecordInvalid:
                        # A valid live owner may repair old malformed metadata;
                        # it must still replace the entire generation atomically.
                        old = None
                    if old is not None:
                        if profile.started_at < old.started_at:
                            raise WorkerRejected("WORKER_SCAN_CLOCK_REGRESSION")
                        if old.run_id == profile.run_id and old.cycle >= profile.cycle:
                            raise WorkerRejected("WORKER_SCAN_GENERATION_CHANGED")
                        for key in COVERAGE:
                            try:
                                item = decode_record(stored.get(metadata_key(key)))
                            except ScanRecordInvalid:
                                continue
                            if item.run_id == old.run_id and item.cycle == old.cycle:
                                if any(
                                    moment is not None and moment > profile.started_at
                                    for moment in (item.started_at, item.finished_at)
                                ):
                                    raise WorkerRejected("WORKER_SCAN_CLOCK_REGRESSION")
                connection.execute(_UPSERT, {"key": PROFILE_KEY, "value": encode_profile(profile)})
                for key in COVERAGE:
                    connection.execute(
                        _UPSERT,
                        {"key": metadata_key(key), "value": encode_record(records[key])},
                    )
                self.presence.assert_owned()
            self.presence.assert_owned()
            return True
        except WorkerRejected:
            raise
        except ScanRecordInvalid:
            raise WorkerRejected("WORKER_SCAN_RECORD_INVALID") from None
        except Exception:
            logging.getLogger(__name__).warning("Worker scan profile recording unavailable")
            # A recording outage must not hide a concurrent loss of ownership.
            self.presence.assert_owned()
            return False

    def _phase(self, profile, component, previous, current):
        self.presence.assert_owned()
        try:
            with self.engine.begin() as connection:
                result = connection.execute(
                    _UPDATE,
                    {
                        "key": metadata_key(component),
                        "value": encode_record(current),
                        "previous": encode_record(previous),
                        "profile_key": PROFILE_KEY,
                        "profile": encode_profile(profile),
                    },
                )
                if result.rowcount != 1:
                    raise WorkerRejected("WORKER_SCAN_GENERATION_CHANGED")
                self.presence.assert_owned()
            self.presence.assert_owned()
            return True
        except WorkerRejected:
            raise
        except ScanRecordInvalid:
            raise WorkerRejected("WORKER_SCAN_RECORD_INVALID") from None
        except Exception:
            logging.getLogger(__name__).warning("Worker scan phase recording unavailable")
            self.presence.assert_owned()
            return False

    def run_cycle(self, producers):
        # This operational guard remains fatal and precedes every business call.
        self.guard(self.engine, research_only=self.research_only)
        self.presence.assert_owned()
        if self.presence.database != self.engine.url.database:
            raise WorkerRejected("WORKER_DATABASE_IDENTITY_MISMATCH")
        if (
            type(producers) is not dict
            or set(producers) != set(COVERAGE)
            or any(not callable(producer) for producer in producers.values())
        ):
            raise WorkerRejected("WORKER_SCAN_PRODUCERS_INVALID")
        if self.cycle >= MAX_SAFE:
            raise WorkerRejected("WORKER_SCAN_GENERATION_CHANGED")
        self.cycle += 1
        profile = Profile(
            self.run_id,
            self.cycle,
            "research_only" if self.research_only else "full",
            self.market_enabled,
            self.disclosures_enabled,
            self.profiles_enabled,
            self.fund_cash_sources_enabled,
            self.stock_profiles_enabled,
            self.stock_daily_enabled,
            "test" in self.presence.database.lower().split("_"),
            self._now(),
        )
        records = {
            key: ScanRecord(self.run_id, self.cycle, policy(profile, key), None, None)
            for key in COVERAGE
        }
        recorded = self._begin(profile, records)
        for key in ORDER:
            self.presence.assert_owned()
            if records[key].phase != "pending":
                continue
            started = self._now()
            running = ScanRecord(self.run_id, self.cycle, "running", started, None)
            started_recorded = recorded and self._phase(profile, key, records[key], running)
            try:
                result = producers[key]()
            except WorkerRejected:
                raise
            except Exception:
                phase = "raised"
                logging.getLogger(__name__).warning("Worker scan call raised; retry next cycle")
            else:
                errors = (
                    key in FINANCIAL - {"order_confirmation"} and _dispatch_errors(result)
                ) or (key == "market_research" and _research_errors(result))
                phase = "dispatch_errors" if errors else "returned"
            finished = self._now()
            self.presence.assert_owned()
            if started_recorded:
                completed = ScanRecord(self.run_id, self.cycle, phase, started, finished)
                self._phase(profile, key, running, completed)
        return profile
