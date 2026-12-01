"""GEO DataSets (NCBI): series GSE relacionadas con próstata."""
from __future__ import annotations

from datetime import date
from typing import Iterator

from .. import equations
from .base import Collector, Item, dedupe_keywords
from .ncbi import EUTILS, base_params, iter_id_windows, make_http

BATCH = 200


def build_term(global_cfg: dict) -> str:
    return equations.geo(global_cfg)


def _date(s: str | None) -> str | None:
    # "2021/03/05" -> "2021-03-05"
    if not s:
        return None
    s = s.replace("/", "-")[:10]
    return s if len(s) == 10 else None


def parse_esummary(data: dict) -> list[Item]:
    res = data.get("result") or {}
    items = []
    for uid in res.get("uids", []):
        r = res.get(uid) or {}
        acc = r.get("accession") or ""
        if not acc.startswith("GSE") or not r.get("title"):
            continue
        gdstype = [t.strip() for t in (r.get("gdstype") or "").split(";") if t.strip()]
        items.append(Item(
            uid=f"geo:{acc}", source="geo", kind="dataset", title=r["title"].strip(),
            abstract=(r.get("summary") or "").strip(), journal="GEO (NCBI)",
            published=_date(r.get("pdat")),
            url=f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={acc}",
            keywords=dedupe_keywords(gdstype + ([r["taxon"]] if r.get("taxon") else [])),
            extra={"accession": acc, "taxon": r.get("taxon"), "gdstype": gdstype,
                   "n_samples": r.get("n_samples"), "platform": r.get("gpl"),
                   "pubmed_ids": r.get("pubmedids") or []},
        ))
    return items


class GEOCollector(Collector):
    name = "geo"
    kind = "dataset"

    def __init__(self, cfg, global_cfg, http=None, store=None):
        super().__init__(cfg, global_cfg, http or make_http(), store)

    def collect(self, since: date, until: date) -> Iterator[Item]:
        term = build_term(self.global_cfg)
        for ids in iter_id_windows(self.http, "gds", term, "pdat", since, until):
            for i in range(0, len(ids), BATCH):
                data = self.http.post_json(f"{EUTILS}/esummary.fcgi", data={
                    **base_params(), "db": "gds", "retmode": "json",
                    "id": ",".join(ids[i:i + BATCH])})
                yield from parse_esummary(data)
