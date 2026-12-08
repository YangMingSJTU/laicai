"""Button-only local maintenance read; no backup, decryption or database IO."""

from fastapi import APIRouter, HTTPException, Request, Response

from laicai.platform.backup_schedule import status

router = APIRouter(tags=["platform"])
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


@router.get("/backup-schedule")
def backup_schedule_status(request: Request, response: Response):
    if request.query_params:
        raise HTTPException(400, detail={"code": "SCHEDULE_QUERY_INVALID"}, headers=HEADERS)
    response.headers.update(HEADERS)
    return status(request.app.state.settings)
