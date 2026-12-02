"""Persistent circuit breaker for source-site access restrictions.

The marker deliberately stores only a generic reason and a URL without query
strings or fragments. It never stores page HTML, credentials, cookies, or tokens.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

SITE_ACCESS_PAUSE_FILENAME = "site-access-paused.json"


class SiteAccessPausedError(RuntimeError):
    """Raised when collection must stop until site access is restored manually."""


@dataclass(frozen=True, slots=True)
class SiteAccessPause:
    paused_at: str
    reason: str
    page_url: str | None = None


def site_access_pause_path(database_path: str | Path) -> Path:
    """Place the site-access marker beside the selected archive database."""
    return Path(database_path).parent / SITE_ACCESS_PAUSE_FILENAME


def detect_site_access_limit(body_text: str) -> bool:
    """Recognize common usage-limit and request-throttling interstitials."""
    patterns = (
        r"usage\s+limit\s+reached",
        r"you['’]ve\s+reached\s+your\s+current\s+usage\s+limit",
        r"too\s+many\s+requests",
        r"rate\s*limit(?:ed|ing)?",
        r"request\s+limit\s+exceeded",
    )
    normalized = str(body_text or "")
    return any(re.search(pattern, normalized, re.IGNORECASE) for pattern in patterns)


def _safe_page_url(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def write_site_access_pause(
    path: str | Path,
    *,
    reason: str,
    page_url: str | None = None,
) -> SiteAccessPause:
    """Atomically persist a durable pause marker without sensitive page data."""
    marker_path = Path(path)
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    pause = SiteAccessPause(
        paused_at=datetime.now(timezone.utc).isoformat(),
        reason=" ".join(str(reason).split())[:300] or "Source-site access is unavailable",
        page_url=_safe_page_url(page_url),
    )
    payload = {
        "paused_at": pause.paused_at,
        "reason": pause.reason,
        "page_url": pause.page_url,
    }
    temporary_path = marker_path.with_name(marker_path.name + ".tmp")
    temporary_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary_path, marker_path)
    return pause


def read_site_access_pause(path: str | Path) -> SiteAccessPause | None:
    """Read the pause marker; malformed existing markers fail closed."""
    marker_path = Path(path)
    if not marker_path.exists():
        return None
    try:
        payload = json.loads(marker_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("pause marker is not a JSON object")
        paused_at = payload.get("paused_at")
        reason = payload.get("reason")
        page_url = payload.get("page_url")
        if not isinstance(paused_at, str) or not isinstance(reason, str):
            raise ValueError("pause marker is missing required fields")
        if page_url is not None and not isinstance(page_url, str):
            raise ValueError("pause marker URL has an invalid type")
        return SiteAccessPause(
            paused_at=paused_at,
            reason=reason,
            page_url=_safe_page_url(page_url),
        )
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError):
        return SiteAccessPause(
            paused_at="unknown",
            reason="Pause marker exists but is unreadable; refusing automatic site access",
            page_url=None,
        )
