"""Alerts for whoever runs the site: an ntfy push, or an email to the admins.

Both are optional. A push that fails falls back to email, so one broken
channel doesn't hide a problem.
"""

from __future__ import annotations

import logging

import httpx
from sqlalchemy import select

from . import mailer
from .db import tx, users
from .settings import settings

log = logging.getLogger(__name__)


def send(title: str, message: str, link: str) -> bool:
    """True when at least one channel took the alert."""
    return _push(title, message, link) or _email(title, message, link)


def _push(title: str, message: str, link: str) -> bool:
    if not settings.ntfy_enabled:
        return False
    try:
        r = httpx.post(
            settings.ntfy_url,
            headers={"Authorization": f"Bearer {settings.ntfy_token}"} if settings.ntfy_token else {},
            json={"topic": settings.ntfy_topic, "title": title, "message": message, "priority": 4, "click": link},
            timeout=10,
        )
        r.raise_for_status()
        return True
    except Exception:  # noqa: BLE001 - email is next
        log.warning("push alert failed", exc_info=True)
        return False


def _email(title: str, message: str, link: str) -> bool:
    if not settings.mail_enabled:
        return False
    with tx() as conn:
        admins = conn.execute(select(users.c.email).where(users.c.is_admin.is_(True))).scalars().all()
    return any([mailer.send(to, f"Clams: {title}", f"{message}\n\n{link}") for to in admins])
