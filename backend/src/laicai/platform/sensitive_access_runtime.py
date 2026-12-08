"""Same-thread authentication observations; no database IO under the auth lock."""

from dataclasses import dataclass, field
from datetime import UTC, datetime

from laicai.platform.access_control import AccessRejected
from laicai.platform.sensitive_access_capture import Registration, observe


@dataclass(frozen=True, repr=False)
class AccessDecision:
    token: str | None = field(repr=False)
    payload: dict | None = field(repr=False)
    error: AccessRejected | None = field(repr=False)
    registration: Registration

    def __repr__(self):
        return "AccessDecision(<redacted>)"


def capture_rejection(context, action, error, occurred_at=None):
    outcome = "unavailable" if error.code == "ACCESS_LOGIN_UNAVAILABLE" else "rejected"
    return observe(
        context,
        action=action,
        outcome=outcome,
        reason=error.code,
        occurred_at=occurred_at or datetime.now(UTC),
    )


def login_observed(runtime, password, old_token, context):
    try:
        token, payload = runtime.login(password, old_token)
    except AccessRejected as error:
        return AccessDecision(None, None, error, capture_rejection(context, "access.login", error))
    except Exception:
        try:
            observe(
                context,
                action="access.login",
                outcome="unavailable",
                reason="ACCESS_RUNTIME_UNAVAILABLE",
            )
        except BaseException:
            pass
        raise
    registration = observe(
        context, action="access.login", outcome="session_created", reason="ACCESS_SESSION_CREATED"
    )
    return AccessDecision(token, payload, None, registration)


def logout_observed(runtime, token, context):
    try:
        runtime.logout(token)
    except Exception:
        try:
            observe(
                context,
                action="access.logout",
                outcome="unavailable",
                reason="ACCESS_RUNTIME_UNAVAILABLE",
            )
        except BaseException:
            pass
        raise
    return observe(
        context,
        action="access.logout",
        outcome="logout_processed",
        reason="ACCESS_LOGOUT_PROCESSED",
    )
