"""cBioPortal: estudios de cáncer de próstata."""
from __future__ import annotations

from datetime import date
from typing import Iterator

from .base import Collector, Item, dedupe_keywords
from ..text import norm, strip_html

URL = "https://www.cbioportal.org/api/studies"


def is_prostate(s: dict) -> bool:
    blob = norm(" ".join([
        s.get("name", ""), s.get("description", ""), s.get("cancerTypeId", ""),
        (s.get("cancerType") or {}).get("name", "")]))
    return "prostat" in blob or (s.get("cancerTypeId") or "").lower() == "prad"


def parse_study(s: dict) -> Item | None:
    sid = s.get("studyId")
    if not sid or not is_prostate(s):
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

    def collect(self, since: date, until: date) -> Iterator[Item]:
        data = self.http.get_json(
            URL, params={"projection": "DETAILED"}, headers={"Accept": "application/json"})
        for s in data:
            item = parse_study(s)
            if item:
                yield item
