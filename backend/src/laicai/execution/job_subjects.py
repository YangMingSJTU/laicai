"""Bound job discovery to the actual database and already activated accounts.

These are identity/discovery filters, never source approval or finance permission.
The called business service must still reconstruct the complete account history.
"""

from sqlalchemy import and_, exists, or_, select

from laicai.execution import subjects
from laicai.execution.models import SimulationAccount, SimulationFact


def modes(session):
    database = subjects.require_database(session, "real")
    return ("fixture", "real") if "test" in database.lower().split("_") else ("real",)


def account_clause(session, model=SimulationAccount, *, activated=True):
    identity = and_(
        model.data_mode.in_(modes(session)),
        or_(
            and_(model.data_mode == "fixture", model.instrument_id.like("TEST:%")),
            and_(model.data_mode == "real", ~model.instrument_id.like("TEST:%")),
        ),
    )
    if not activated:
        return identity
    # The mutable projection is not evidence that a created account was enabled.
    # Old mechanism helpers may start running; normal v8 creations require their
    # immutable resume or independent first-submit fact before automatic work.
    activation = exists(
        select(SimulationFact.id).where(
            SimulationFact.account_id == model.id,
            SimulationFact.operation.in_(("resume", "submit")),
        )
    )
    return and_(identity, or_(model.binding["initial_state"].astext == "running", activation))


def require_account(session, row, *, activated=False):
    if row is None or row.data_mode not in modes(session):
        raise subjects.SubjectRejected("SIMULATION_JOB_ACCOUNT_INVALID")
    identity = subjects.require_account_subject(session, row)
    if activated:
        from laicai.execution import accounts

        account, _, _ = accounts._reconstruct(session, row)
        if account.desired_state == "created":
            raise subjects.SubjectRejected("SIMULATION_NOT_ACTIVATED")
    return identity
