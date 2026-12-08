"""Optional API-side operational monitor; never runs business scheduling."""

import asyncio
import logging

from laicai.platform.incident_collection import publish_once


def _consume(engine, settings):
    from laicai.platform.task_source_delivery import consume_once

    return consume_once(engine, settings)


def _publish(engine, settings, runtime, cycle):
    # Enqueueing is not executor entry. This callback is the actual worker
    # thread's first operation, and a rejected cycle must never publish.
    if not runtime.enter(cycle):
        raise RuntimeError("Incident monitoring cycle unavailable")
    delivery = _consume(engine, settings)
    if delivery["status"] == "busy":
        from laicai.platform.incident_monitor_schemas import PublicationResult

        return PublicationResult(
            contract="platform-incident-publication/v2",
            status="busy",
            database_context=None,
            source_checked_at=None,
            recorded_at=None,
            scope_results={},
            delivery_results={},
            observations=0,
        ).model_dump()
    result = publish_once(engine, settings)
    if result["status"] == "recorded":
        result["observations"] += delivery["observations"]
        # The later publisher snapshot owns each scope's pending projection.
        # Aggregate has_more must not turn healthy reads into failures or leak
        # another scope's backlog into this one.
    return result


async def run_monitor(engine, settings, runtime):
    try:
        while True:
            cycle = runtime.queue()
            try:
                running = asyncio.get_running_loop().run_in_executor(
                    None, _publish, engine, settings, runtime, cycle
                )
            except Exception:
                runtime.fail(cycle)
                logging.getLogger(__name__).warning("Incident monitoring cycle unavailable")
                await asyncio.sleep(60)
                continue
            cancelled = False
            while True:
                try:
                    # Shield the actual thread, not just its await. Disposal
                    # waits for its transaction/commit to finish even on cancel.
                    result = await asyncio.shield(running)
                    if not runtime.finish(cycle, result):
                        runtime.fail(cycle)
                    break
                except asyncio.CancelledError:
                    cancelled = True
                    runtime.stopping()
                    if running.done() and (
                        running.cancelled()
                        or isinstance(running.exception(), asyncio.CancelledError)
                    ):
                        # Re-shielding a terminal cancelled producer cannot
                        # yield. A cancelled await with a pending executor must
                        # still drain its actual thread before stopping.
                        runtime.fail(cycle)
                        raise
                except Exception:
                    runtime.fail(cycle)
                    logging.getLogger(__name__).warning("Incident monitoring cycle unavailable")
                    break
            if cancelled:
                raise asyncio.CancelledError
            await asyncio.sleep(60)
    except asyncio.CancelledError:
        runtime.stopping()
        raise
    finally:
        runtime.stopped()
