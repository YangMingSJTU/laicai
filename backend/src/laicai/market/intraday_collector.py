"""Minute collection belongs to the service lifespan, independently of any browser."""

import asyncio
import logging

from laicai.market.intraday_contract import (
    IntradayRejected,
    configured_source,
)
from laicai.market.intraday_time import COLLECTION_INTERVAL_SECONDS


def collect_once(engine, settings):
    from laicai.market.intraday_service import ingest, record_failure
    from laicai.market.intraday_transport import fetch

    url = configured_source(settings)
    if url is None:
        return {"status": "unconfigured", "quotes": 0, "alerts": 0}
    if engine is None:
        raise IntradayRejected("INTRADAY_DATABASE_UNAVAILABLE")
    try:
        batch, received_at = fetch(url)
        return ingest(engine, url, batch, received_at=received_at)
    except IntradayRejected as error:
        record_failure(engine, url, reason=error.code)
        return {"status": "unavailable", "quotes": 0, "alerts": 0}


async def run_collector(engine, settings):
    """Cancel cooperatively: returning/raising confirms the actual DB/HTTP thread drained."""
    if configured_source(settings) is None:
        return
    while True:
        running = asyncio.create_task(asyncio.to_thread(collect_once, engine, settings))
        cancelled = False
        while True:
            try:
                await asyncio.shield(running)
                break
            except asyncio.CancelledError:
                cancelled = True
                if running.done():
                    # Retrieve any terminal exception before acknowledging cancellation.
                    running.result()
                    break
            except Exception:
                # Static diagnostics only; the original failure is reflected in DB
                # when storage is available. No old quote is presented as fresh.
                logging.getLogger(__name__).warning("Intraday monitor collection unavailable")
                break
        if cancelled:
            raise asyncio.CancelledError
        await asyncio.sleep(COLLECTION_INTERVAL_SECONDS)
