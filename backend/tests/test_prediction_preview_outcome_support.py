"""No database: fake leases and real pytest report/fixture ordering only."""

import json
import logging
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import prediction_preview_outcome_support as support
import pytest

pytest_plugins = ["pytester"]


def report(observer, phase, outcome, *, item=None, xfail=False):
    value = SimpleNamespace(when=phase, outcome=outcome)
    if xfail:
        value.wasxfail = "controlled"
    hook = observer.pytest_runtest_makereport(item or observer.item, SimpleNamespace(when=phase))
    next(hook)
    with pytest.raises(StopIteration) as stopped:
        hook.send(value)
    assert stopped.value.value is value
    return value


class Manager:
    def __init__(self, fault=None):
        self.plugins = {}
        self.fault = fault
        self.unregister_attempted = False

    def register(self, plugin, name):
        if self.fault != "register_noop":
            self.plugins[name] = plugin
        if self.fault == "register_append_raise":
            raise RuntimeError("PRIVATE_REGISTER_MESSAGE")

    def get_plugin(self, name):
        return self.plugins.get(name)

    def unregister(self, plugin):
        self.unregister_attempted = True
        if self.fault == "unregister_raise":
            raise RuntimeError("PRIVATE_UNREGISTER_MESSAGE")
        if self.fault != "unregister_noop":
            self.plugins = {key: item for key, item in self.plugins.items() if item is not plugin}


def case(fault=None):
    manager = Manager(fault)
    item = SimpleNamespace(path=support.TARGET, name=sorted(support.CASE_NAMES)[0])
    request = SimpleNamespace(node=item, config=SimpleNamespace(pluginmanager=manager))
    state = {"dropped": False, "retained": False, "dispose_attempted": False}
    logger = logging.Logger("isolated-prediction-preview-unit-pool")
    if fault == "pool_add_noop":
        logger.addHandler = lambda _handler: None
    elif fault == "pool_remove_noop":
        logger.removeHandler = lambda _handler: None
    engine = SimpleNamespace(pool=SimpleNamespace(logger=logger))

    @contextmanager
    def lease(_settings, *, preserve_on_error_codes):
        assert preserve_on_error_codes == frozenset({support.UNKNOWN})
        try:
            yield SimpleNamespace(settings="synthetic-unit-only")
        except BaseException as error:
            state["error"] = error
            state["retained"] = vars(error).get("code") in preserve_on_error_codes
            state["dropped"] = not state["retained"]
            raise
        else:
            state["dropped"] = True

    def dispose(_engine):
        state["dispose_attempted"] = True
        if fault == "dispose_false":
            return False
        if fault == "dispose_raise":
            error = RuntimeError("PRIVATE_DRIVER_PASSWORD")
            error.sqlstate = "08006"
            raise error
        if fault == "swallowed_pool_error":
            logger.error("PRIVATE_POOL_PASSWORD")
        return True

    context = support.retained_preview_case(
        request,
        "synthetic-unit-only",
        lease_factory=lease,
        engine_factory=lambda _: engine,
        task_factory=lambda *_a, **_k: SimpleNamespace(
            tasks={"research.observe_registered": "synthetic-task-only"}
        ),
        dispose=dispose,
    )
    return context, manager, item, state, logger


def observer(manager):
    return next(iter(manager.plugins.values()))


def safe_leaves(error):
    if isinstance(error, BaseExceptionGroup):
        return [leaf for child in error.exceptions for leaf in safe_leaves(child)]
    return [error]


def test_exact_pass_report_then_confirmed_disposal_keeps_normal_drop():
    context, manager, _item, state, logger = case()
    with context as value:
        assert value.task == "synthetic-task-only"
        report(observer(manager), "setup", "passed")
        report(observer(manager), "call", "passed")
    assert state == {"dropped": True, "retained": False, "dispose_attempted": True}
    assert manager.plugins == {} and manager.unregister_attempted and logger.handlers == []


@pytest.mark.parametrize("outcome", ["failed", "skipped", None, "xfail", "foreign"])
def test_failed_skipped_missing_or_foreign_call_report_retains_owned_database(outcome):
    context, manager, _item, state, logger = case()
    with pytest.raises(support.OutcomeUnconfirmed) as failure:
        with context:
            original_setup = report(observer(manager), "setup", "passed")
            if outcome == "foreign":
                report(observer(manager), "call", "passed", item=object())
            elif outcome is not None:
                original_call = report(
                    observer(manager),
                    "call",
                    "passed" if outcome == "xfail" else outcome,
                    xfail=outcome == "xfail",
                )
                assert original_call.outcome == ("passed" if outcome == "xfail" else outcome)
            assert original_setup.outcome == "passed"
    assert failure.value.reason == "call_unconfirmed"
    assert state["retained"] and not state["dropped"] and state["dispose_attempted"]
    assert not manager.plugins and not logger.handlers


@pytest.mark.parametrize(
    "fault",
    [
        "register_noop",
        "register_append_raise",
        "unregister_noop",
        "unregister_raise",
        "dispose_false",
        "dispose_raise",
        "swallowed_pool_error",
        "pool_add_noop",
        "pool_remove_noop",
    ],
)
def test_unknown_observer_or_cleanup_cannot_drop_after_a_pass(fault):
    context, manager, _item, state, logger = case(fault)
    with pytest.raises(BaseException) as caught:
        with context:
            report(observer(manager), "setup", "passed")
            report(observer(manager), "call", "passed")
    assert vars(caught.value)["code"] == support.UNKNOWN
    assert state["retained"] and not state["dropped"]
    assert manager.unregister_attempted
    for error in safe_leaves(caught.value):
        assert type(error) is support.OutcomeUnconfirmed
        assert "PRIVATE" not in str(error) and "PRIVATE" not in repr(vars(error))
    if fault not in {"register_noop", "register_append_raise"}:
        assert state["dispose_attempted"]
    if fault == "pool_remove_noop":
        assert logger.handlers
        for handler in list(logger.handlers):
            logging.Logger.removeHandler(logger, handler)
    else:
        assert not logger.handlers


def test_call_unknown_is_first_when_engine_disposal_also_fails():
    context, manager, _item, state, _logger = case("dispose_raise")
    with pytest.raises(BaseExceptionGroup) as caught:
        with context:
            report(observer(manager), "setup", "passed")
            report(observer(manager), "call", "failed")
    leaves = safe_leaves(caught.value)
    assert [error.reason for error in leaves] == ["call_unconfirmed", "engine_disposal_unconfirmed"]
    assert leaves[1].sqlstate == "08006" and vars(caught.value)["code"] == support.UNKNOWN
    assert state["retained"] and not state["dropped"]


@pytest.mark.parametrize(
    "primary", [RuntimeError("PRIVATE_PRIMARY"), KeyboardInterrupt(), SystemExit(130)]
)
def test_direct_primary_preserves_safe_kind_before_secondary_cleanup(primary):
    context, manager, _item, state, _logger = case("dispose_raise")
    with pytest.raises(BaseExceptionGroup) as caught:
        with context:
            raise primary
    first, second = safe_leaves(caught.value)
    expected = (
        "interrupted"
        if isinstance(primary, KeyboardInterrupt)
        else "system_exit"
        if isinstance(primary, SystemExit)
        else "exception"
    )
    assert (first.reason, first.kind) == ("case_unconfirmed", expected)
    assert second.reason == "engine_disposal_unconfirmed"
    assert "PRIVATE" not in str(caught.value) and "PRIVATE" not in repr(vars(first))
    assert state["retained"] and manager.unregister_attempted


def test_mutated_exception_code_and_args_are_never_copied_to_the_retention_signal():
    context, _manager, _item, state, _logger = case()
    primary = support.OutcomeUnconfirmed()
    primary.code = "PRIVATE_DRIVER_CODE"
    primary.args = ("PRIVATE_DRIVER_PASSWORD",)
    primary.reason = {"PRIVATE": "arbitrary"}
    with pytest.raises(support.OutcomeUnconfirmed) as caught:
        with context:
            raise primary
    assert vars(caught.value)["code"] == support.UNKNOWN
    assert caught.value.reason == "case_unconfirmed"
    assert "PRIVATE" not in str(caught.value) and "PRIVATE" not in repr(vars(caught.value))
    assert state["retained"] and not state["dropped"]


@pytest.mark.parametrize("wrong", ["path", "name"])
def test_retention_helper_has_only_this_module_and_exact_five_cases(wrong):
    context, manager, item, state, _logger = case()
    if wrong == "path":
        item.path = support.TARGET.with_name("test_unrelated.py")
    else:
        item.name = "test_unrelated"
    with pytest.raises(support.OutcomeUnconfirmed), context:
        pass
    assert not state["dropped"] and not state["retained"] and not manager.plugins


@pytest.mark.parametrize("mode", ["pass", "call_fail", "cleanup_unknown", "missing_call"])
def test_real_pytest_call_report_precedes_owned_fixture_retention(pytester, monkeypatch, mode):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    pytester.makepyfile(
        prediction_preview_outcome_support=Path(support.__file__).read_text(encoding="utf-8")
    )
    pytester.makepyfile(
        test_prediction_input_preview_pg=f"""
import json,logging
from pathlib import Path
from contextlib import contextmanager
from types import SimpleNamespace
import pytest
from prediction_preview_outcome_support import retained_preview_case,UNKNOWN,CallObserver
MODE={mode!r}
STATE={{"events":[],"dropped":False,"retained":False}}
@contextmanager
def lease(settings,*,preserve_on_error_codes):
    STATE["events"].append("lease-created")
    try:
        yield SimpleNamespace(settings="FAKE_NO_DATABASE")
    except BaseException as error:
        STATE["retained"]=vars(error).get("code") in preserve_on_error_codes
        STATE["dropped"]=not STATE["retained"]
        STATE["events"].append("retain" if STATE["retained"] else "drop")
        raise
    else:
        STATE["dropped"]=True
        STATE["events"].append("drop")
    finally:
        Path("observed.json").write_text(json.dumps(STATE),encoding="utf-8")
@pytest.fixture
def owned(request):
    engine=SimpleNamespace(pool=SimpleNamespace(logger=logging.Logger("fake-pool")))
    def dispose(value):
        plugins=[p for p in request.config.pluginmanager.get_plugins()
                 if isinstance(p,CallObserver)]
        assert len(plugins)==1
        STATE["phases_at_dispose"]=dict(plugins[0].phases)
        STATE["events"].append("dispose-after-"+plugins[0].phases.get("call","missing"))
        if MODE=="cleanup_unknown":
            raise RuntimeError("PRIVATE_DRIVER_PASSWORD_SHOULD_NOT_RENDER")
        return True
    with retained_preview_case(
        request,None,lease_factory=lease,engine_factory=lambda _:engine,
        task_factory=lambda *_a,**_k:SimpleNamespace(
            tasks={{"research.observe_registered":None}}
        ),dispose=dispose
    ) as value:
        yield value
@pytest.fixture
def later(owned):
    if MODE=="missing_call":
        pytest.fail("ORIGINAL_SETUP_FAILED")
def test_exact_current_input_http_reads_full_seals_without_issuance_or_writes(owned,later):
    STATE["events"].append("call")
    assert MODE!="call_fail","ORIGINAL_CALL_FAILED"
"""
    )
    result = pytester.runpytest_subprocess("-q", "--tb=short", "-p", "no:cacheprovider")
    if mode == "pass":
        result.assert_outcomes(passed=1)
    elif mode == "call_fail":
        result.assert_outcomes(failed=1, errors=1)
        assert "ORIGINAL_CALL_FAILED" in result.stdout.str()
    elif mode == "cleanup_unknown":
        result.assert_outcomes(passed=1, errors=1)
        assert "PRIVATE_DRIVER_PASSWORD_SHOULD_NOT_RENDER" not in result.stdout.str()
    else:
        result.assert_outcomes(errors=2)
        assert "ORIGINAL_SETUP_FAILED" in result.stdout.str()
    state = json.loads((pytester.path / "observed.json").read_text(encoding="utf-8"))
    if mode == "pass":
        assert state["dropped"] and not state["retained"]
        assert state["events"][-2:] == ["dispose-after-passed", "drop"]
    else:
        assert state["retained"] and not state["dropped"]
        assert state["events"][-1] == "retain"
    assert state["phases_at_dispose"].get("call") == (
        None if mode == "missing_call" else "failed" if mode == "call_fail" else "passed"
    )
