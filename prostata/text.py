"""Normalización de texto para búsqueda (sin tildes, minúsculas, solo [a-z0-9])."""
from __future__ import annotations

import html
import re
import unicodedata

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_TAGS = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"\s+")


def norm(text: str | None) -> str:
    if not text:
        return ""
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return _NON_ALNUM.sub(" ", t).strip()


def search_blob(*parts: str | None) -> str:
    """Texto indexable: ' palabra1 palabra2 ... ' (con espacios en los extremos)."""
    return " " + norm(" ".join(p for p in parts if p)) + " "


def norm_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    d = doi.strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/",
                   "http://dx.doi.org/", "doi:"):
        if d.startswith(prefix):
            d = d[len(prefix):]
    return d or None


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    return _SPACES.sub(" ", html.unescape(_TAGS.sub(" ", text))).strip()
