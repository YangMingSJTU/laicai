"""Read-only opportunities routes. Startup owns configuration; GET never writes."""

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response

from laicai.market import opportunities_charts as charts
from laicai.market import opportunities_service as service

router = APIRouter(prefix="/opportunities", tags=["opportunities"])
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _configuration(request, response):
    for key, value in HEADERS.items():
        response.headers[key] = value
    if request.query_params:
        raise HTTPException(422, detail={"code": "OPPORTUNITIES_QUERY_INVALID"}, headers=HEADERS)
    root = getattr(request.app.state, "opportunities_root", None)
    public = getattr(request.app.state, "opportunities_public", True)
    if type(public) is not bool:
        raise HTTPException(503, detail={"code": "OPPORTUNITIES_UNAVAILABLE"}, headers=HEADERS)
    return None if root is None else Path(root), public


def _read(request, response, analysis_id=None):
    root, public = _configuration(request, response)
    if analysis_id is not None and re.fullmatch(r"[0-9a-f]{64}", analysis_id) is None:
        raise HTTPException(422, detail={"code": "OPPORTUNITIES_ID_INVALID"}, headers=HEADERS)
    try:
        kwargs = {}
        reader = getattr(request.app.state, "opportunities_monitor_reader", None)
        if root is not None and reader is not None:
            try:
                kwargs["monitor_snapshot"] = reader()
            except Exception:
                kwargs["monitor_snapshot"] = (
                    None  # Withdraw, never fall back to cached eligibility.
                )
        return service.read_snapshot(root, analysis_id=analysis_id, public=public, **kwargs)
    except Exception:
        raise HTTPException(
            503, detail={"code": "OPPORTUNITIES_UNAVAILABLE"}, headers=HEADERS
        ) from None


@router.get("")
def latest(request: Request, response: Response):
    return _read(request, response)


@router.get("/history")
def history(request: Request, response: Response):
    root, public = _configuration(request, response)
    try:
        return service.read_history(root, public=public)
    except Exception:
        raise HTTPException(
            503, detail={"code": "OPPORTUNITIES_UNAVAILABLE"}, headers=HEADERS
        ) from None


@router.get("/history/{analysis_id}")
def historical(analysis_id: str, request: Request, response: Response):
    return _read(request, response, analysis_id)


@router.get("/{analysis_id}/charts")
def daily_charts(analysis_id: str, request: Request, response: Response):
    root, public = _configuration(request, response)
    try:
        return charts.read_charts(
            root,
            analysis_id,
            public=public,
            public_history=getattr(request.app.state, "opportunities_charts_public", False),
        )
    except charts.Unavailable as error:
        raise HTTPException(error.status, detail={"code": error.code}, headers=HEADERS) from None
    except Exception:
        raise HTTPException(
            503, detail={"code": "OPPORTUNITIES_CHART_UNAVAILABLE"}, headers=HEADERS
        ) from None
