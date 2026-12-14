"""Request-scoped authenticated ownership identity.

The value is set only by the authentication middleware. Dataset stores use it
to scope every operation; callers never supply an owner id in an API payload.
Unauthenticated local development uses a single explicit local workspace.
"""
from contextvars import ContextVar

LOCAL_OWNER_ID = "local"
_current_owner_id: ContextVar[str] = ContextVar("sg_insight_owner_id", default=LOCAL_OWNER_ID)


def current_owner_id() -> str:
    return _current_owner_id.get()


def set_current_owner_id(owner_id: str):
    if not isinstance(owner_id, str) or not owner_id:
        raise ValueError("An authenticated owner identity is required.")
    return _current_owner_id.set(owner_id)


def reset_current_owner_id(token) -> None:
    _current_owner_id.reset(token)
