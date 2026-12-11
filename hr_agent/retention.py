"""Retention policy configuration and deadline presentation."""

import os
from datetime import datetime, timedelta, timezone

DEFAULT_RETENTION_DAYS = 30


def retention_days():
    days = int(os.getenv("HR_AGENT_RETENTION_DAYS", str(DEFAULT_RETENTION_DAYS)))
    if not 1 <= days <= 36500:
        raise ValueError("HR_AGENT_RETENTION_DAYS must be between 1 and 36500")
    return days


def deadline_view(requested_at, status, days):
    due = requested_at.astimezone(timezone.utc) + timedelta(days=days)
    overdue = status != "completed" and due <= datetime.now(timezone.utc)
    return {
        "dueAt": due.isoformat(),
        "deadlineOverdue": overdue,
        "processingStatus": "overdue_pending" if overdue else status,
    }
