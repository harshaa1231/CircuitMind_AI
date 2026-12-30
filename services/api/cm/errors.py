"""Pipeline errors. Every message is safe to show a user: no keys, paths or stack traces (SECURITY.md §4.3)."""


class CMError(Exception):
    code = "ERROR"
    stage = None
    http = 500

    def __init__(self, message: str, *, stage: str | None = None):
        super().__init__(message)
        self.message = message
        if stage:
            self.stage = stage

    def as_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, "stage": self.stage}}


class QuotaExceeded(CMError):
    code, http = "QUOTA_EXCEEDED", 429


class CallBudgetExceeded(CMError):
    code, http = "CALL_BUDGET_EXCEEDED", 429


class ModelOutputInvalid(CMError):
    code, http = "MODEL_OUTPUT_INVALID", 502


class ModelUnavailable(CMError):
    code, http = "MODEL_UNAVAILABLE", 503


class CacheMiss(CMError):
    code, http = "CACHE_MISS", 503


def quota_reset_text(now=None) -> str:
    """Gemini free-tier quotas reset at midnight Pacific. → 'until 13:30 IST (00:00 PT)' with today's real offsets."""
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo
    pt, ist = ZoneInfo("America/Los_Angeles"), ZoneInfo("Asia/Kolkata")
    now = (now or datetime.now(timezone.utc)).astimezone(pt)
    reset = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    r_ist = reset.astimezone(ist)
    day = "today" if r_ist.date() == now.astimezone(ist).date() else "tomorrow"
    return f"until {r_ist:%H:%M} IST {day} ({reset:%H:%M} PT)"


def quota_message(now=None) -> str:
    return (f"Live parsing is out of free quota {quota_reset_text(now)}; "
            "the demo boards below run from cache.")


class RunCancelled(CMError):
    code, http = "CANCELLED", 409


class UserKeyRejected(CMError):
    code, http = "USER_KEY_REJECTED", 401
