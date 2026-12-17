"""PoB2 build code & URL importer (poe.ninja/poe2/pob, pobb.in, maxroll, pob.codes, poe2db, pastebin, rentry)."""

from __future__ import annotations

import base64
import re
import zlib

import httpx

URL_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^https?://poe2?\.ninja/(?:poe2/)?pob/raw/([A-Za-z0-9_-]+)"), "https://poe.ninja/poe2/pob/raw/{id}"),
    (re.compile(r"^https?://poe2?\.ninja/(?:poe2/)?pob/([A-Za-z0-9_-]+)"), "https://poe.ninja/poe2/pob/raw/{id}"),
    (re.compile(r"^https?://pobb\.in/(?:pob/)?([A-Za-z0-9_-]+)"), "https://pobb.in/pob/{id}"),
    (re.compile(r"^https?://maxroll\.gg/poe2/pob/([A-Za-z0-9_-]+)"), "https://maxroll.gg/poe2/api/pob/{id}"),
    (re.compile(r"^https?://pob\.codes/b/([A-Za-z0-9_-]+)"), "https://api.pob.codes/{id}/raw"),
    (re.compile(r"^https?://poe2db\.tw/pob/([A-Za-z0-9_-]+)"), "https://poe2db.tw/pob/{id}/raw"),
    (re.compile(r"^https?://pastebin\.com/(?:raw/)?([A-Za-z0-9]+)"), "https://pastebin.com/raw/{id}"),
    (re.compile(r"^https?://rentry\.co/(?:paste/)?([A-Za-z0-9_-]+)"), "https://rentry.co/paste/{id}/raw"),
]


class PoB2ShareCodeCodec:
    """Encodes and decodes PoB2 zlib + urlsafe-base64 share codes."""

    @staticmethod
    def decode(code: str) -> str:
        cleaned = "".join(code.split()).replace("-", "+").replace("_", "/")
        pad = (-len(cleaned)) % 4
        raw = base64.b64decode(cleaned + ("=" * pad))
        return zlib.decompress(raw).decode("utf-8")

    @staticmethod
    def encode(xml_text: str) -> str:
        compressed = zlib.compress(xml_text.encode("utf-8"), level=9)
        return base64.urlsafe_b64encode(compressed).decode("ascii")


class BuildImporter:
    """Loads PoB2 XML from raw XML, share codes, or remote PoB share URLs."""

    def __init__(self, timeout: float = 20.0) -> None:
        self.timeout = timeout

    @staticmethod
    def resolve_url(url: str) -> str:
        cleaned = url.strip()
        for pat, template in URL_PATTERNS:
            m = pat.match(cleaned)
            if m:
                return template.format(id=m.group(1))
        return cleaned

    def load(self, xml_or_code_or_url: str) -> tuple[str, str]:
        raw = xml_or_code_or_url.strip()
        if raw.startswith("<"):
            return raw, "xml"
        if raw.startswith(("http://", "https://")):
            dl_url = self.resolve_url(raw)
            resp = httpx.get(
                dl_url,
                timeout=self.timeout,
                follow_redirects=True,
                headers={"User-Agent": "Path of Building/PoE2-Workbench"},
            )
            resp.raise_for_status()
            body = resp.text.strip()
            if body.startswith("<"):
                return body, f"url:{dl_url}"
            return PoB2ShareCodeCodec.decode(body), f"url:{dl_url}"
        return PoB2ShareCodeCodec.decode(raw), "share_code"


def resolve_pob_download_url(url: str) -> str:
    return BuildImporter.resolve_url(url)


def decode_pob2_share_code(code: str) -> str:
    return PoB2ShareCodeCodec.decode(code)


def encode_pob2_share_code(xml_text: str) -> str:
    return PoB2ShareCodeCodec.encode(xml_text)


def load_pob2_xml_from_input(xml_or_code_or_url: str, timeout: float = 20.0) -> tuple[str, str]:
    return BuildImporter(timeout=timeout).load(xml_or_code_or_url)
