"""Outcome retention for only the five owned prediction-input PG cases.

Pytest resumes yield fixtures with next(), even when the call failed. This
per-item observer bridges that outcome into the original database lease. It
never changes a pytest report or the lease's ownership/cleanup rules.
"""

import logging
import re
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from laicai.platform.local_control import dispose_checked

UNKNOWN = "PREDICTION_PREVIEW_TEST_OUTCOME_UNCONFIRMED"
TARGET = Path(__file__).with_name("test_prediction_input_preview_pg.py")
CASE_NAMES = frozenset(
    {
        "test_exact_current_input_http_reads_full_seals_without_issuance_or_writes",
        "test_known_missing_requirements_keep_available_input_facts[False-20]",
        "test_known_missing_requirements_keep_available_input_facts[True-5000]",
        "test_wrong_release_missing_record_and_changed_instance_do_not_select_another_fact",
        "test_future_new_head_cannot_be_hidden_by_old_successful_observation",
    }
)


class OutcomeUnconfirmed(RuntimeError):
    def __init__(self, reason="unconfirmed", kind="exception", sqlstate=None):
        self.code = UNKNOWN
        self.reason = (
            reason
            if type(reason) is str
            and reason
            in {
                "unconfirmed",
                "setup_unconfirmed",
                "case_unconfirmed",
                "call_unconfirmed",
                "engine_disposal_unconfirmed",
                "pool_witness_unconfirmed",
                "observer_detach_unconfirmed",
            }
            else "unconfirmed"
        )
        self.kind = (
            kind
            if type(kind) is str and kind in {"exception", "interrupted", "system_exit"}
            else "exception"
        )
        self.sqlstate = (
            sqlstate if type(sqlstate) is str and re.fullmatch(r"[A-Z0-9]{5}", sqlstate) else None
        )
        super().__init__(self.code)


def _require(value, reason="unconfirmed"):
    if not value:
        raise OutcomeUnconfirmed(reason)


def _safe_error(error, reason):
    if type(error) is OutcomeUnconfirmed:
        # Rebuild even our own mutable exception: never propagate a changed code/args.
        fields = vars(error)
        original_reason = fields.get("reason")
        return OutcomeUnconfirmed(
            original_reason
            if type(original_reason) is str and original_reason != "unconfirmed"
            else reason,
            fields.get("kind"),
            fields.get("sqlstate"),
        )
    # Never copy exception text/args/arbitrary code into a teardown report.
    try:
        sqlstate = getattr(error, "sqlstate", None)
    except BaseException:
        sqlstate = None
    return OutcomeUnconfirmed(
        reason,
        "interrupted"
        if isinstance(error, KeyboardInterrupt)
        else "system_exit"
        if isinstance(error, SystemExit)
        else "exception",
        sqlstate,
    )


class CallObserver:
    def __init__(self, item):
        self.item = item
        self.phases = {}
        self.unknown = False

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_makereport(self, item, call):
        try:
            report = yield
        except BaseException:
            if item is self.item:
                self.unknown = True
            raise
        if item is self.item and call.when in {"setup", "call"}:
            try:
                phase = call.when
                if (
                    phase in self.phases
                    or report.when != phase
                    or report.outcome not in {"passed", "failed", "skipped"}
                    or hasattr(report, "wasxfail")
                ):
                    self.unknown = True
                else:
                    self.phases[phase] = report.outcome
            except BaseException:
                self.unknown = True
        return report

    def passed(self):
        return not self.unknown and self.phases == {"setup": "passed", "call": "passed"}


class PoolWitness(logging.Handler):
    """Keep a boolean only, from engine creation until checked disposal/close."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.failed = False
        self.logger = None
        self.attached = False

    def emit(self, _record):
        self.failed = True

    def attach(self, engine):
        logger = engine.pool.logger
        self.logger = getattr(logger, "logger", logger)
        _require(isinstance(self.logger, logging.Logger))
        self.attached = True
        self.logger.addHandler(self)
        _require(self in self.logger.handlers)

    def finish(self):
        confirmed = self.attached and not self.failed
        try:
            if self.attached:
                self.logger.removeHandler(self)
                confirmed = confirmed and self not in self.logger.handlers
        except BaseException:
            confirmed = False
        finally:
            self.attached = False
            try:
                self.close()
            except BaseException:
                confirmed = False
        return confirmed and not self.failed


def _raise_retained(primary, secondary):
    errors = ([primary] if primary is not None else []) + secondary
    if len(errors) == 1 and isinstance(errors[0], OutcomeUnconfirmed):
        raise errors[0]
    failure = BaseExceptionGroup(UNKNOWN, errors or [OutcomeUnconfirmed()])
    # The unchanged lease inspects the instance dictionary, not class attributes.
    failure.code = UNKNOWN
    raise failure from None


@contextmanager
def retained_preview_case(
    request, settings, *, lease_factory, engine_factory, task_factory, dispose=dispose_checked
):
    _require(Path(request.node.path) == TARGET and request.node.name in CASE_NAMES)
    with lease_factory(settings, preserve_on_error_codes=frozenset({UNKNOWN})) as lease:
        observer = CallObserver(request.node)
        manager = request.config.pluginmanager
        name = "prediction-preview-owned-outcome-" + uuid4().hex
        registered = False
        engine = None
        witness = PoolWitness()
        primary = None
        secondary = []
        phase = "setup_unconfirmed"
        try:
            # Removal is attempted even if registration appends then raises.
            registered = True
            manager.register(observer, name)
            _require(manager.get_plugin(name) is observer)
            engine = engine_factory(lease.settings)
            witness.attach(engine)
            app = task_factory(lease.settings, synchronous=True)
            phase = "case_unconfirmed"
            yield SimpleNamespace(
                engine=engine,
                settings=lease.settings,
                task=app.tasks["research.observe_registered"],
            )
            _require(observer.passed(), "call_unconfirmed")
        except BaseException as error:
            primary = _safe_error(error, phase)
        finally:
            if engine is not None:
                try:
                    _require(dispose(engine) is True, "engine_disposal_unconfirmed")
                except BaseException as error:
                    secondary.append(_safe_error(error, "engine_disposal_unconfirmed"))
            try:
                _require(witness.finish(), "pool_witness_unconfirmed")
            except BaseException as error:
                secondary.append(_safe_error(error, "pool_witness_unconfirmed"))
            if registered:
                try:
                    manager.unregister(observer)
                    _require(manager.get_plugin(name) is None, "observer_detach_unconfirmed")
                except BaseException as error:
                    secondary.append(_safe_error(error, "observer_detach_unconfirmed"))
        if primary is not None or secondary:
            _raise_retained(primary, secondary)
