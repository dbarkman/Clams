"""Google Safe Browsing Lookup API (v4). Off until CLAMS_SAFE_BROWSING_KEY is set.

A lookup failure never blocks shortening: the check is a filter, not a gate
that takes the site down with it.
"""

from __future__ import annotations

import logging

import httpx

from .settings import settings

log = logging.getLogger(__name__)

ENDPOINT = "https://safebrowsing.googleapis.com/v4/threatMatches:find"


BATCH = 500  # the API's limit per request


def is_unsafe(url: str) -> bool:
    if not settings.safe_browsing_key:
        return False
    try:
        return bool(_matches([url]))
    except Exception:  # noqa: BLE001 - see module docstring
        log.warning("safe browsing lookup failed", exc_info=True)
        return False


def lookup(urls: list[str]) -> set[str]:
    """The listed ones among `urls`. Unlike is_unsafe, a failure raises, so a review can't pass by not running."""
    bad: set[str] = set()
    for i in range(0, len(urls), BATCH):
        batch = urls[i:i + BATCH]
        hits = _matches(batch)
        if hits <= set(batch):
            bad |= hits
        else:  # Google wrote an address differently from us; ask one at a time to see whose it is
            bad |= {u for u in batch if _matches([u])}
    return bad


def _matches(urls: list[str]) -> set[str]:
    body = {
        "client": {"clientId": "clams", "clientVersion": "1.0"},
        "threatInfo": {
            "threatTypes": ["MALWARE", "SOCIAL_ENGINEERING", "UNWANTED_SOFTWARE", "POTENTIALLY_HARMFUL_APPLICATION"],
            "platformTypes": ["ANY_PLATFORM"],
            "threatEntryTypes": ["URL"],
            "threatEntries": [{"url": u} for u in urls],
        },
    }
    # In a header, not the query string: httpx logs every URL, and its errors quote them.
    r = httpx.post(ENDPOINT, headers={"X-Goog-Api-Key": settings.safe_browsing_key}, json=body, timeout=10 if len(urls) > 1 else 3)
    r.raise_for_status()
    return {m.get("threat", {}).get("url", "") for m in r.json().get("matches") or []}
