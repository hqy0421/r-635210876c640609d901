from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, order=True)
class Finding:
    code: str
    subject: str
    detail: str

    def record(self):
        return {
            "code": self.code,
            "subject": self.subject,
            "detail": self.detail,
        }
