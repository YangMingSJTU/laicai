"""PostgreSQL-backed, single-local-workspace watchlist; no market ingestion side effects."""

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from laicai.market.catalog import CatalogIdentityUnavailable as CatalogIdentityUnavailable
from laicai.market.catalog import public_instrument_summary, registered_instrument
from laicai.market.models import Instrument, WatchlistItem
from laicai.market.schemas import InstrumentSummary, WatchlistEntry, WatchlistResponse


def list_watchlist(engine: Engine) -> WatchlistResponse:
    with Session(engine) as session:
        rows = session.execute(
            select(Instrument, WatchlistItem.added_at)
            .join(WatchlistItem, WatchlistItem.instrument_id == Instrument.id)
            .order_by(WatchlistItem.added_at.desc(), WatchlistItem.instrument_id)
        ).all()
        items = [
            WatchlistEntry(
                instrument=public_instrument_summary(
                    InstrumentSummary.model_validate(instrument, from_attributes=True)
                ),
                added_at=added_at,
            )
            for instrument, added_at in rows
        ]
    return WatchlistResponse(items=items, total=len(items))


def add_watchlist(engine: Engine, instrument: InstrumentSummary) -> WatchlistEntry:
    with Session(engine) as session, session.begin():
        instrument = registered_instrument(session, instrument)
        # A no-op update returns the original timestamp atomically, including concurrent PUTs.
        statement = insert(WatchlistItem).values(instrument_id=instrument.id)
        added_at = session.execute(
            statement.on_conflict_do_update(
                index_elements=[WatchlistItem.instrument_id],
                set_={"instrument_id": statement.excluded.instrument_id},
            ).returning(WatchlistItem.added_at)
        ).scalar_one()
    return WatchlistEntry(instrument=instrument, added_at=added_at)


def remove_watchlist(
    engine: Engine, instrument_id: str, *, allow_unregistered: bool = False
) -> bool:
    with Session(engine) as session, session.begin():
        # Removal remains possible after an identity leaves the configured/addable catalog.
        if not allow_unregistered and session.get(Instrument, instrument_id) is None:
            return False
        session.execute(delete(WatchlistItem).where(WatchlistItem.instrument_id == instrument_id))
    return True
