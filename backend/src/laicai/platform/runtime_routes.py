"""API-process startup identity; no database, provider or filesystem read."""

from fastapi import APIRouter, HTTPException, Request, Response

from laicai.platform.runtime_identity import RuntimeIdentity

router = APIRouter(tags=["platform"])
NO_STORE = {"Cache-Control": "no-store"}


@router.get("/runtime", response_model=RuntimeIdentity)
def runtime_identity(request: Request, response: Response):
    if request.query_params:
        raise HTTPException(400, detail={"code": "RUNTIME_QUERY_INVALID"}, headers=NO_STORE)
    identity = getattr(request.app.state, "local_runtime_identity", None)
    if not isinstance(identity, RuntimeIdentity):
        raise HTTPException(503, detail={"code": "RUNTIME_IDENTITY_UNAVAILABLE"}, headers=NO_STORE)
    response.headers.update(NO_STORE)
    return identity
