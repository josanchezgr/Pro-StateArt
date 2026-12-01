"""Europe PMC: preprints (bioRxiv, medRxiv, Research Square...) y registros fuera de MEDLINE."""
from __future__ import annotations

from datetime import date
from typing import Iterator

from .. import equations
from ..text import strip_html
from .base import Collector, Item, dedupe_keywords

URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
PAGE = 1000


def build_query(cfg: dict, global_cfg: dict, since: date, until: date) -> str:
    q = equations.europepmc(global_cfg)
    q += f" AND (FIRST_PDATE:[{since.isoformat()} TO {until.isoformat()}])"
    if cfg.get("exclude_medline", True):
        q += " NOT SRC:MED"
    return q


def parse_result(r: dict) -> Item | None:
    title = strip_html(r.get("title"))
    rid, src = r.get("id"), r.get("source")
    if not title or not rid:
        return None
    pmid, doi = r.get("pmid"), (r.get("doi") or "").lower() or None
    uid = f"pmid:{pmid}" if pmid else (f"doi:{doi}" if doi else f"epmc:{src}:{rid}")
    kws = list((r.get("keywordList") or {}).get("keyword", []))
    kws += [m.get("descriptorName", "") for m in
            (r.get("meshHeadingList") or {}).get("meshHeading", [])]
    journal = ((r.get("journalInfo") or {}).get("journal") or {}).get("title") \
        or r.get("journalTitle") \
        or (r.get("bookOrReportDetails") or {}).get("publisher") or ""
    pub = r.get("firstPublicationDate") or (f"{r['pubYear']}-01-01" if r.get("pubYear") else None)
    return Item(
        uid=uid, source="europepmc", kind="article", title=title,
        abstract=strip_html(r.get("abstractText")), authors=r.get("authorString", ""),
        journal=journal, published=pub, url=f"https://europepmc.org/article/{src}/{rid}",
        doi=doi, keywords=dedupe_keywords(kws),
        extra={"epmc_source": src, "epmc_id": rid, "pmid": pmid, "pmcid": r.get("pmcid"),
               "is_preprint": src == "PPR"},
    )


class EuropePMCCollector(Collector):
    name = "europepmc"
    kind = "article"
    min_interval = 0.2

    def collect(self, since: date, until: date) -> Iterator[Item]:
        query = build_query(self.cfg, self.global_cfg, since, until)
        cursor = "*"
        while True:
            data = self.http.get_json(URL, params={
                "query": query, "format": "json", "resultType": "core",
                "pageSize": PAGE, "cursorMark": cursor})
            results = (data.get("resultList") or {}).get("result", [])
            for r in results:
                item = parse_result(r)
                if item:
                    yield item
            nxt = data.get("nextCursorMark")
            if not results or not nxt or nxt == cursor:
                return
            cursor = nxt
