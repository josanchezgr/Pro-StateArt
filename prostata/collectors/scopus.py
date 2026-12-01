"""Scopus Search API (Elsevier). Requiere SCOPUS_API_KEY (gratis en https://dev.elsevier.com).

Con la vista STANDARD no devuelve resumen ni palabras clave; la vista COMPLETE sí, pero exige
acceso institucional (tu red universitaria o un SCOPUS_INSTTOKEN).
"""
from __future__ import annotations

import os
from datetime import date
from typing import Iterator

from .. import equations
from .base import Collector, Item, dedupe_keywords

URL = "https://api.elsevier.com/content/search/scopus"


def build_query(global_cfg: dict, since: date, until: date) -> str:
    q = equations.scopus(global_cfg)
    if (until - since).days > 120:       # carga inicial: por año de publicación
        return f"{q} AND PUBYEAR > {since.year - 1}"
    return f"{q} AND ORIG-LOAD-DATE AFT {since:%Y%m%d}"   # incremental: por fecha de carga


def parse_entry(e: dict) -> Item | None:
    title = (e.get("dc:title") or "").strip()
    sid = (e.get("dc:identifier") or "").replace("SCOPUS_ID:", "")
    if not title or "error" in e:
        return None
    doi = (e.get("prism:doi") or "").lower() or None
    pmid = e.get("pubmed-id")
    uid = f"pmid:{pmid}" if pmid else (f"doi:{doi}" if doi else f"scopus:{sid}")
    url = next((l.get("@href") for l in e.get("link", []) if l.get("@ref") == "scopus"), "")
    kws = [k.strip() for k in (e.get("authkeywords") or "").split("|")]
    first_author = e.get("dc:creator") or ""
    return Item(
        uid=uid, source="scopus", kind="article", title=title,
        abstract=e.get("dc:description") or "",
        authors=f"{first_author} et al." if first_author else "",
        journal=e.get("prism:publicationName") or "",
        published=(e.get("prism:coverDate") or None), url=url or (f"https://doi.org/{doi}" if doi else ""),
        doi=doi, keywords=dedupe_keywords(kws),
        extra={"scopus_id": sid, "type": e.get("subtypeDescription"),
               "cited_by": e.get("citedby-count")},
    )


class ScopusCollector(Collector):
    name = "scopus"
    kind = "article"
    min_interval = 0.3
    requires_env = "SCOPUS_API_KEY"

    def collect(self, since: date, until: date) -> Iterator[Item]:
        headers = {"X-ELS-APIKey": os.environ["SCOPUS_API_KEY"], "Accept": "application/json"}
        if os.environ.get("SCOPUS_INSTTOKEN"):
            headers["X-ELS-Insttoken"] = os.environ["SCOPUS_INSTTOKEN"]
        params = {"query": build_query(self.global_cfg, since, until),
                  "count": int(self.cfg.get("count", 25)),
                  "view": self.cfg.get("view", "STANDARD"), "cursor": "*"}
        while True:
            data = self.http.get_json(URL, params=params, headers=headers)
            sr = data.get("search-results") or {}
            entries = [e for e in sr.get("entry", []) if "error" not in e]
            for e in entries:
                item = parse_entry(e)
                if item:
                    yield item
            nxt = (sr.get("cursor") or {}).get("@next")
            if not entries or not nxt or nxt == params["cursor"]:
                return
            params["cursor"] = nxt
