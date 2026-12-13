"""PoB2 build code & URL importer (poe.ninja/poe2/pob, pobb.in, maxroll, pob.codes, poe2db, pastebin, rentry)."""

from __future__ import annotations

import base64
import re
import zlib

import httpx

# Mirrors PathOfBuilding-PoE2/src/Modules/BuildSiteTools.lua
URL_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"^https?://poe2?\.ninja/(?:poe2/)?pob/raw/([A-Za-z0-9_-]+)"),
        "https://poe.ninja/poe2/pob/raw/{id}",
    ),
    (
        re.compile(r"^https?://poe2?\.ninja/(?:poe2/)?pob/([A-Za-z0-9_-]+)"),
        "https://poe.ninja/poe2/pob/raw/{id}",
    ),
    (re.compile(r"^https?://pobb\.in/(?:pob/)?([A-Za-z0-9_-]+)"), "https://pobb.in/pob/{id}"),
    (re.compile(r"^https?://maxroll\.gg/poe2/pob/([A-Za-z0-9_-]+)"), "https://maxroll.gg/poe2/api/pob/{id}"),
    (re.compile(r"^https?://pob\.codes/b/([A-Za-z0-9_-]+)"), "https://api.pob.codes/{id}/raw"),
    (re.compile(r"^https?://poe2db\.tw/pob/([A-Za-z0-9_-]+)"), "https://poe2db.tw/pob/{id}/raw"),
    (re.compile(r"^https?://pastebin\.com/(?:raw/)?([A-Za-z0-9]+)"), "https://pastebin.com/raw/{id}"),
    (re.compile(r"^https?://rentry\.co/(?:paste/)?([A-Za-z0-9_-]+)"), "https://rentry.co/paste/{id}/raw"),
]


def resolve_pob_download_url(url: str) -> str:
    """Resolve a user-supplied PoB share link (e.g. poe.ninja/poe2/pob/2835c) to its raw code URL."""
    cleaned = url.strip()
    for pat, template in URL_PATTERNS:
        m = pat.match(cleaned)
        if m:
            return template.format(id=m.group(1))
    return cleaned


def decode_pob2_share_code(code: str) -> str:
    """Decode standard PoB2 zlib + urlsafe-base64 share code to XML string."""
    cleaned = "".join(code.split()).replace("-", "+").replace("_", "/")
    pad = (-len(cleaned)) % 4
    raw = base64.b64decode(cleaned + ("=" * pad))
    return zlib.decompress(raw).decode("utf-8")


def encode_pob2_share_code(xml_text: str) -> str:
    """Encode PoB2 XML into standard zlib + urlsafe-base64 share code."""
    compressed = zlib.compress(xml_text.encode("utf-8"), level=9)
    return base64.urlsafe_b64encode(compressed).decode("ascii")


def load_pob2_xml_from_input(xml_or_code_or_url: str, timeout: float = 20.0) -> tuple[str, str]:
    """Accept raw XML, a PoB2 share code, or a share URL (poe.ninja/pobb.in/maxroll/etc.).

    Returns `(xml_text, source_kind)`.
    """
    raw = xml_or_code_or_url.strip()
    if raw.startswith("<"):
        return raw, "xml"

    if raw.startswith(("http://", "https://")):
        dl_url = resolve_pob_download_url(raw)
        resp = httpx.get(
            dl_url,
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": "Path of Building/PoE2-Workbench"},
        )
        resp.raise_for_status()
        body = resp.text.strip()
        if body.startswith("<"):
            return body, f"url:{dl_url}"
        return decode_pob2_share_code(body), f"url:{dl_url}"

    return decode_pob2_share_code(raw), "share_code"
