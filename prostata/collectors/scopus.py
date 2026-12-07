"""Scopus Search API (Elsevier). Requiere SCOPUS_API_KEY (gratis en https://dev.elsevier.com).

Con la vista STANDARD no devuelve resumen ni palabras clave; la vista COMPLETE sí, pero exige
acceso institucional (tu red universitaria o un SCOPUS_INSTTOKEN).

Límites de una clave sin acceso institucional (comprobados con la API):
- 25 resultados por petición como máximo;
- no se puede paginar con `cursor`;
- solo se llega a los primeros 5.000 resultados de cada búsqueda (start + count <= 5000).
Por eso la búsqueda se parte en tramos de menos de 5.000 resultados: primero por año de
publicación y, si un año tiene más, por fecha de carga en Scopus (ORIG-LOAD-DATE), partiendo
el intervalo por la mitad hasta que cada tramo quepa. La cuota es de 20.000 peticiones por
semana: en la carga inicial se guardan los años terminados para retomar donde quedó si se
agota (la API responde 429 y la ejecución termina con error; la siguiente continúa).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import date, timedelta
from typing import Iterator

from .. import equations
from .base import Collector, Item, dedupe_keywords

log = logging.getLogger("prostata.scopus")

URL = "https://api.elsevier.com/content/search/scopus"
PAGE = 25          # máximo por petición sin acceso institucional
WINDOW = 5000      # máximo alcanzable por búsqueda (start + count)
FIRST_LOAD = date(1995, 1, 1)   # Scopus da error 500 con fechas de carga más antiguas


def build_query(global_cfg: dict, since: date, until: date) -> str:
    """Consulta de una ejecución incremental (por fecha de carga) o, si el rango es largo, la
    base de la carga histórica (por año de publicación)."""
    q = equations.scopus(global_cfg)
    if (until - since).days > 120:       # carga inicial: por año de publicación
        return f"{q} AND PUBYEAR > {since.year - 1}"
    return f"{q} AND ORIG-LOAD-DATE AFT {since:%Y%m%d}"   # incremental: por fecha de carga


def load_window(a: date, b: date) -> str:
    """Registros cargados en Scopus entre a y b, ambos incluidos (AFT y BEF son estrictos)."""
    return (f"ORIG-LOAD-DATE AFT {a - timedelta(days=1):%Y%m%d} "
            f"AND ORIG-LOAD-DATE BEF {b + timedelta(days=1):%Y%m%d}")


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

    # ---------- peticiones ----------
    def _headers(self) -> dict:
        headers = {"X-ELS-APIKey": os.environ["SCOPUS_API_KEY"], "Accept": "application/json"}
        if os.environ.get("SCOPUS_INSTTOKEN"):
            headers["X-ELS-Insttoken"] = os.environ["SCOPUS_INSTTOKEN"]
        return headers

    def _page(self, query: str, start: int) -> tuple[int, list[dict]]:
        params = {"query": query, "count": min(int(self.cfg.get("count", PAGE)), PAGE),
                  "start": start, "view": self.cfg.get("view", "STANDARD")}
        sr = self.http.get_json(URL, params=params, headers=self._headers()).get("search-results") or {}
        total = int(sr.get("opensearch:totalResults") or 0)
        return total, [e for e in sr.get("entry", []) if "error" not in e]

    def _fetch(self, query: str, first: tuple[int, list[dict]] | None = None) -> Iterator[Item]:
        """Todas las páginas de una búsqueda que cabe en la ventana de 5.000."""
        total, entries = first or self._page(query, 0)
        start = 0
        while True:
            for e in entries:
                item = parse_entry(e)
                if item:
                    yield item
            start += PAGE
            if not entries or start >= min(total, WINDOW):
                return
            _, entries = self._page(query, start)

    def _slice(self, query: str, a: date, b: date) -> Iterator[Item]:
        """Registros de `query` cargados entre a y b; parte el intervalo si no caben."""
        q = f"{query} AND {load_window(a, b)}"
        first = self._page(q, 0)
        total = first[0]
        if total <= WINDOW:
            yield from self._fetch(q, first)
        elif a >= b:   # un solo día con más de 5.000: no se puede partir más
            log.warning("[scopus] %s: %d resultados en un día; solo se traen 5.000", a, total)
            yield from self._fetch(q, first)
        else:
            mid = a + (b - a) // 2
            yield from self._slice(query, a, mid)
            yield from self._slice(query, mid + timedelta(days=1), b)

    def _chunk(self, query: str, until: date) -> Iterator[Item]:
        """Una búsqueda completa: de una vez si cabe, o partida por fecha de carga."""
        first = self._page(query, 0)
        if first[0] <= WINDOW:
            yield from self._fetch(query, first)
        else:
            yield from self._slice(query, FIRST_LOAD, until)

    # ---------- recorrido ----------
    def collect(self, since: date, until: date) -> Iterator[Item]:
        base = equations.scopus(self.global_cfg)
        if (until - since).days <= 120:   # incremental: lo cargado en Scopus desde `since`
            yield from self._slice(base, since, until)
            return
        # Carga histórica: año por año, del más antiguo al más reciente, guardando los
        # terminados para retomar si se agota la cuota semanal.
        key = "scopus:years_done:" + hashlib.sha1(f"{base}|{since}".encode()).hexdigest()[:12]
        done = set(json.loads(self.store.get(key) or "[]")) if self.store is not None else set()
        for year in range(since.year, until.year + 1):
            if year in done:
                continue
            log.info("[scopus] año %d", year)
            yield from self._chunk(f"{base} AND PUBYEAR = {year}", until)
            if year < until.year:   # el año en curso sigue creciendo: no se da por terminado
                done.add(year)
                if self.store is not None:
                    self.store.set(key, json.dumps(sorted(done)))
        if self.store is not None:
            self.store.set(key, "[]")   # carga completa: un --full futuro empieza de cero
