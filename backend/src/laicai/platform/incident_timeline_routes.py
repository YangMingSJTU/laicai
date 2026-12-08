"""One incident's read-only timeline, anchored to the selected parent event."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.platform import incident_pages, incident_timeline_pages
from laicai.platform.health import database_health
from laicai.platform.incident_routes import NO_STORE, _fail
from laicai.platform.incident_schemas import MAX_SAFE, Scope
from laicai.platform.incident_timeline_schemas import TimelinePage


class TimelineRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def validated(request):
            allowed = {"scope", "head_event_id", "watermark", "limit", "cursor"}
            if set(request.query_params) - allowed or any(
                len(request.query_params.getlist(key)) != 1 for key in request.query_params
            ):
                raise _fail("INCIDENTS_QUERY_INVALID", 400)
            try:
                return await handler(request)
            except RequestValidationError:
                raise _fail("INCIDENTS_REQUEST_INVALID", 422) from None

        return validated


router = APIRouter(prefix="/system", tags=["platform"], route_class=TimelineRoute)


@router.get("/incidents/{incident_id}/events", response_model=TimelinePage)
def get_incident_events(
    request: Request,
    response: Response,
    incident_id: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")],
    head_event_id: Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")],
    watermark: Annotated[int, Query(ge=1, le=MAX_SAFE)],
    scope: Scope = "real",
    limit: Annotated[int, Query(ge=1, le=20)] = 20,
    cursor: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
):
    from laicai.platform.incident_store import IncidentError, read_timeline_page

    response.headers.update(NO_STORE)
    arguments = dict(
        scope=scope,
        incident_id=incident_id,
        head_event_id=head_event_id,
        watermark=watermark,
        limit=limit,
    )
    try:
        now = datetime.now(UTC)
        incident_timeline_pages.decode_cursor(cursor, **arguments, now=now)
        engine = request.app.state.engine
        if database_health(engine).status != "ready":
            raise _fail("INCIDENTS_STORAGE_UNAVAILABLE", 503)
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin(), Session(connection, autoflush=False) as session:
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SELECT 1"))
                now = datetime.now(UTC)
                database = incident_pages.database_identity(session, scope=scope)
                context = incident_timeline_pages.decode_cursor(
                    cursor, **arguments, now=now, database=database
                )
                return read_timeline_page(
                    session,
                    scope=scope,
                    incident_id=incident_id,
                    watermark=watermark,
                    expected_event_id=head_event_id,
                    limit=limit,
                    now=now,
                    database=database,
                    cursor=context,
                )
    except (IncidentError, incident_pages.IncidentPageError) as error:
        raise _fail(error.code, error.status) from None
    except HTTPException:
        raise
    except Exception:
        raise _fail("INCIDENTS_STORAGE_UNAVAILABLE", 503) from None
