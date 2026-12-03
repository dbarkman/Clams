"""Validating the long URLs people shorten.

Only http(s) to a real-looking public host. Links back to cla.ms itself are
refused (they would loop or hide another Clam). No URL is ever fetched by the
server, so there is no request forgery surface here.
"""

from __future__ import annotations

import hashlib
import ipaddress
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from .settings import settings

MAX_URL = 8000


class BadURL(ValueError):
    pass


def normalize(raw: str) -> str:
    url = (raw or "").strip()
    if not url:
        raise BadURL("Paste a link to shorten.")
    if len(url) > MAX_URL:
        raise BadURL("That link is too long to shorten (8,000 characters max).")
    if "://" not in url:
        url = "https://" + url
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise BadURL("That doesn't look like a web address.") from exc
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise BadURL("Only http and https links can be shortened.")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or any(c.isspace() for c in url):
        raise BadURL("That doesn't look like a web address.")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise BadURL("That link points at a private address.")
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        ip = None
        if "." not in host:
            raise BadURL("That doesn't look like a web address.")
    if ip is not None and not ip.is_global:
        raise BadURL("That link points at a private address.")
    if host == settings.short_host or host == "www." + settings.short_host:
        raise BadURL("That's already a Clam!")
    netloc = parts.netloc
    # Lower-case the host part only; paths and queries are case-sensitive.
    if parts.hostname:
        userinfo, _, hostport = netloc.rpartition("@")
        netloc = (userinfo + "@" if userinfo else "") + hostport.lower()
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, parts.fragment))


# Per-click and per-person tracking IDs. They identify one click, one ad view or
# one email recipient, so a shared link never needs them. Always removed.
CLICK_IDS = frozenset(
    {
        "fbclid", "gclid", "gclsrc", "dclid", "gbraid", "wbraid", "msclkid", "yclid",
        "igshid", "twclid", "ttclid", "li_fat_id", "epik", "sccid", "srsltid", "rb_clickid",
        "mc_cid", "mc_eid", "_kx", "mkt_tok", "vero_id", "vero_conv", "wickedid",
        "oly_anon_id", "oly_enc_id", "_openstat", "_ga", "_gl",
        "_hsenc", "_hsmi", "__hssc", "__hstc", "__hsfp", "hsctatracking",
    }
)
# Campaign tags (utm_*). Removed unless the person asks to keep them, since
# marketers shorten tagged links on purpose.
CAMPAIGN_PREFIX = "utm_"


def strip_tracking(url: str, *, keep_campaign: bool = False) -> tuple[str, list[str]]:
    """Remove tracking parameters from the query string.

    Returns the cleaned URL and the names removed. Every other parameter keeps
    its original spelling, encoding and order; an untouched URL comes back as-is.
    """
    parts = urlsplit(url)
    if not parts.query:
        return url, []
    kept: list[str] = []
    removed: list[str] = []
    for piece in parts.query.split("&"):
        name = unquote_plus(piece.split("=", 1)[0]).strip().lower()
        if name in CLICK_IDS or (not keep_campaign and name.startswith(CAMPAIGN_PREFIX)):
            removed.append(name)
        else:
            kept.append(piece)
    if not removed:
        return url, []
    query = "&".join(p for p in kept if p)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment)), removed


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def url_hash(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def domain_candidates(host: str) -> list[str]:
    """example.co.uk -> [example.co.uk, co.uk, uk]; used to match blocked domains."""
    labels = host.split(".")
    return [".".join(labels[i:]) for i in range(len(labels))]
