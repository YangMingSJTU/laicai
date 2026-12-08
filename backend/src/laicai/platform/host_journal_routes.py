"""Explicit private host history; no source database, scheduler or repair IO."""

from fastapi import APIRouter, HTTPException, Request, Response

from laicai.platform import host_journal as journal
from laicai.platform.access_observation_runtime import run_sensitive_sync
from laicai.platform.host_journal_contract import Page

HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
router = APIRouter(prefix="/system", tags=["platform"])


def unavailable(code="HOST_JOURNAL_UNAVAILABLE", status=503):
    return HTTPException(
        status,
        detail={
            "code": code,
            "message": "本机记录读取未确认，请检查配置后重新读取；不能据此判断没有敏感操作。",
        },
        headers=HEADERS,
    )


@router.get("/host-journal", response_model=Page)
def get_host_journal(request: Request, response: Response):
    response.headers.update(HEADERS)
    if request.query_params:
        raise unavailable("HOST_JOURNAL_QUERY_INVALID", 400)

    def read():
        settings = request.app.state.settings
        return journal.read_page(
            settings.host_journal_root,
            checked_at=journal.now(),
            forbidden_roots=journal.configured_forbidden(settings)
            if settings.host_journal_root is not None
            else (),
        )

    try:
        return run_sensitive_sync(request.app.state, read)
    except Exception as error:
        journal._cleanup(error, request.app.state)
        if (
            isinstance(error, journal.files.HostJournalFilesError)
            and error.code == "HOST_JOURNAL_CAPACITY_EXCEEDED"
        ):
            raise HTTPException(
                503,
                detail={
                    "code": "HOST_JOURNAL_CAPACITY",
                    "message": (
                        "本机目录超过1000次操作的完整读取上限，当前列表未确认；"
                        "请保留原件并使用新的记录目录。"
                    ),
                },
                headers=HEADERS,
            ) from None
        raise unavailable() from None
