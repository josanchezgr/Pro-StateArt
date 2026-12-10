"""cBioPortal: estudios del órgano (patrones de `cbioportal_match` en la config del órgano)."""
from __future__ import annotations

from datetime import date
from typing import Iterator

from .base import Collector, Item, dedupe_keywords
from ..text import norm, strip_html

URL = "https://www.cbioportal.org/api/studies"


DEFAULT_MATCH = ("prostat", "prad")


def matches(s: dict, patterns=DEFAULT_MATCH) -> bool:
    """Un patrón casa si aparece en nombre/descripción/tipo de cáncer o es el id del tipo.

    Los de 4 letras o menos (prad, cesc…) se buscan como palabra completa.
    """
    blob = " " + norm(" ".join([
        s.get("name", ""), s.get("description", ""), s.get("cancerTypeId", ""),
        (s.get("cancerType") or {}).get("name", "")])) + " "
    ctype = (s.get("cancerTypeId") or "").lower()
    for p in patterns:
        n = norm(p or "")
        if n and (n == ctype or (f" {n} " if len(n) <= 4 else n) in blob):
            return True
    return False


def parse_study(s: dict, patterns=DEFAULT_MATCH) -> Item | None:
    sid = s.get("studyId")
    if not sid or not matches(s, patterns):
        return None
    imported = (s.get("importDate") or "")[:10] or None
    ctype = (s.get("cancerType") or {}).get("name", "")
    return Item(
        uid=f"cbioportal:{sid}", source="cbioportal", kind="dataset",
        title=s.get("name", sid), abstract=strip_html(s.get("description")),
        journal="cBioPortal", published=imported,
        url=f"https://www.cbioportal.org/study/summary?id={sid}",
        keywords=dedupe_keywords(["cBioPortal", ctype]),
        extra={"study_id": sid, "samples": s.get("allSampleCount"),
               "pmid": s.get("pmid"), "citation": s.get("citation")},
    )


class CBioPortalCollector(Collector):
    name = "cbioportal"
    kind = "dataset"
    min_interval = 0.2

    @classmethod
    def skip_reason(cls, global_cfg: dict) -> str | None:
        return None if global_cfg.get("cbioportal_match") else "el órgano no define cbioportal_match"

    def collect(self, since: date, until: date) -> Iterator[Item]:
        data = self.http.get_json(
            URL, params={"projection": "DETAILED"}, headers={"Accept": "application/json"})
        patterns = tuple(self.global_cfg.get("cbioportal_match") or ())
        for s in data:
            item = parse_study(s, patterns)
            if item:
                yield item
