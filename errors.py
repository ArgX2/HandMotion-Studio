"""Structured, user-facing errors.

Every failure the user can cause carries a stable ``code`` (documented in API.md), a
Korean explanation of what is wrong, where, how to fix it and, when one exists, an
automatic fallback. Unexpected failures never leak a message or stack trace.
"""

from dataclasses import dataclass, field


@dataclass
class Issue:
    code: str
    message: str
    where: str = ""
    fix: str = ""
    fallback: str | None = None
    data: dict = field(default_factory=dict)

    def dump(self):
        out = {
            "code": self.code,
            "message": self.message,
            "where": self.where,
            "fix": self.fix,
        }
        if self.fallback:
            out["fallback"] = self.fallback
        if self.data:
            out["data"] = self.data
        return out


class AppError(Exception):
    """An error with a stable code. ``status`` is the HTTP status."""

    def __init__(self, issue, status=422, issues=None):
        super().__init__(issue.message)
        self.issue = issue
        self.status = status
        self.issues = issues or [issue]

    def detail(self):
        body = self.issue.dump()
        if len(self.issues) > 1:
            body["issues"] = [i.dump() for i in self.issues]
        return body


def issue(code, message, where="", fix="", fallback=None, **data):
    return Issue(code, message, where, fix, fallback, data)


# Fallback names the UI understands.
NUMERIC = "numeric"  # use the numeric JSON output (no rig needed)
STANDARD = "standard"  # use the built-in standard hand
EXCLUDE = "exclude"  # exclude the offending bones
FINGERS_ONLY = "fingers_only"  # keep the arm still, output fingers only
CONVERT = "convert"  # re-export the file from a DCC tool

INTERNAL = issue(
    "INTERNAL",
    "서버에서 예기치 않은 오류가 발생했습니다.",
    "서버 내부",
    "같은 작업을 한 번 더 시도하세요. 반복되면 수치 모드(JSON)로 저장하거나 서버 로그를 확인하세요.",
    NUMERIC,
)
