"""OpenAlex: una sola consulta que cubre ACM, IEEE, JMIR, MDPI, Nature, Sage, ScienceDirect,
SpringerNature, Taylor & Francis y Wiley.

OpenAlex no se puede filtrar por editorial sin conocer sus IDs internos, así que se busca con la
ecuación central y cada trabajo se clasifica por editorial (dominio del enlace y nombre del host).
Un mismo trabajo se emite una vez por editorial detectada (misma clave `uid`), y la base de datos
los fusiona en un único registro con varias fuentes.
"""
from __future__ import annotations

import hashlib
import os
import re
from datetime import date
from typing import Iterator
from urllib.parse import urlparse

import requests

from .. import equations
from ..config import contact_email
from .base import Collector, Item, dedupe_keywords

URL = "https://api.openalex.org/works"
PAGE = 200
SELECT = ",".join([
    "id", "doi", "ids", "title", "display_name", "publication_date", "abstract_inverted_index",
    "authorships", "primary_location", "locations", "keywords", "primary_topic", "type",
])

# clave → (regex sobre el nombre del host, dominios)
PUBLISHERS: dict[str, tuple[str, list[str]]] = {
    "acm": (r"association for computing machinery|\bacm\b", ["dl.acm.org", "acm.org"]),
    "ieee": (r"institute of electrical and electronics engineers|\bieee\b", ["ieeexplore.ieee.org", "ieee.org"]),
    "jmir": (r"jmir", ["jmir.org"]),
    "mdpi": (r"\bmdpi\b|multidisciplinary digital publishing", ["mdpi.com"]),
    "nature": (r"nature publishing|nature portfolio|^nature\b", ["nature.com"]),
    "sage": (r"\bsage\b", ["sagepub.com"]),
    "sciencedirect": (r"elsevier", ["sciencedirect.com"]),
    "springer": (r"springer", ["link.springer.com", "springer.com"]),
    "taylorfrancis": (r"taylor\s*(&|and)\s*francis|informa", ["tandfonline.com"]),
    "wiley": (r"wiley", ["onlinelibrary.wiley.com", "wiley.com"]),
}


def abstract_from_index(inv: dict | None) -> str:
    if not inv:
        return ""
    pos: dict[int, str] = {}
    for word, idxs in inv.items():
        for i in idxs:
            pos[i] = word
    return " ".join(pos[i] for i in sorted(pos))


def classify(work: dict) -> list[str]:
    """Editoriales detectadas para un trabajo (puede ser más de una)."""
    hosts, domains = [], []
    for loc in [work.get("primary_location")] + list(work.get("locations") or []):
        if not loc:
            continue
        hosts.append(((loc.get("source") or {}).get("host_organization_name") or "").lower())
        domains.append(urlparse(loc.get("landing_page_url") or "").netloc.lower())
    by_domain, by_name = set(), set()
    for key, (rx, doms) in PUBLISHERS.items():
        if any(d == dm or d.endswith("." + dm) for d in domains for dm in doms):
            by_domain.add(key)
        if any(re.search(rx, h) for h in hosts):
            by_name.add(key)
    found = by_domain | by_name
    # "Springer Nature" también es host de las revistas de nature.com: no contarlas como Springer.
    if "nature" in by_domain and "springer" not in by_domain:
        found.discard("springer")
    return sorted(found)


def _doi(w: dict) -> str | None:
    d = w.get("doi") or (w.get("ids") or {}).get("doi")
    return d.lower().replace("https://doi.org/", "") if d else None


def parse_work(w: dict, keep: set[str] | None, only_listed: bool = True) -> list[Item]:
    title = (w.get("title") or w.get("display_name") or "").strip()
    wid = (w.get("id") or "").rsplit("/", 1)[-1]
    if not title or not wid:
        return []
    publishers = classify(w)
    if keep is not None:
        publishers = [p for p in publishers if p in keep]
    if not publishers:
        if only_listed:
            return []
        publishers = ["openalex"]
    pmid = ((w.get("ids") or {}).get("pmid") or "").rsplit("/", 1)[-1]
    doi = _doi(w)
    uid = f"pmid:{pmid}" if pmid else (f"doi:{doi}" if doi else f"openalex:{wid}")
    prim = w.get("primary_location") or {}
    src = prim.get("source") or {}
    authors = [(a.get("author") or {}).get("display_name", "") for a in w.get("authorships", [])]
    authors = [a for a in authors if a]
    if len(authors) > 20:
        authors = authors[:20] + ["et al."]
    kws = [k.get("display_name", "") for k in w.get("keywords", [])]
    kws.append((w.get("primary_topic") or {}).get("display_name", ""))
    url = f"https://doi.org/{doi}" if doi else (prim.get("landing_page_url") or w.get("id", ""))
    return [
        Item(uid=uid, source=p, kind="article", title=title,
             abstract=abstract_from_index(w.get("abstract_inverted_index")),
             authors="; ".join(authors), journal=src.get("display_name") or "",
             published=w.get("publication_date"), url=url, doi=doi,
             keywords=dedupe_keywords(kws),
             extra={"openalex_id": wid, "pmid": pmid or None, "type": w.get("type"),
                    "publishers": publishers})
        for p in publishers
    ]


BUDGET_MSG = (
    "OpenAlex: se agotó el presupuesto diario. Sin clave es muy pequeño y se comparte por IP. "
    "Crea una clave gratis en https://openalex.org/settings/api y ponla en OPENALEX_API_KEY (.env). "
    "Lo ya descargado se conserva y la carga continúa en la siguiente ejecución."
)


AUTH_MSG = (
    "OpenAlex rechazó la petición (401/403): falta la clave o no es válida. "
    "Crea una clave gratis en https://openalex.org/settings/api, ponla en OPENALEX_API_KEY (.env) "
    "y ejecuta `docker compose up -d`. Lo ya descargado se conserva."
)


class OpenAlexCollector(Collector):
    name = "openalex"
    kind = "article"
    min_interval = 0.15

    def collect(self, since: date, until: date) -> Iterator[Item]:
        keep = set(self.cfg.get("publishers") or PUBLISHERS)
        only_listed = self.cfg.get("only_listed_publishers", True)
        search = equations.openalex(self.global_cfg)
        # Firma de la búsqueda: si cambias la ecuación o las editoriales, se vuelve a descargar todo.
        sig = hashlib.sha1((search + ",".join(sorted(keep))).encode()).hexdigest()[:8]
        this_year = date.today().year
        # Año por año, del más reciente al más antiguo. Cada año pasado completo queda marcado
        # como hecho, así una carga larga (limitada por el presupuesto diario) se retoma sola.
        for year in range(until.year, since.year - 1, -1):
            w_since = max(since, date(year, 1, 1))
            w_until = min(until, date(year, 12, 31))
            complete_year = (w_since == date(year, 1, 1) and w_until == date(year, 12, 31)
                             and year < this_year)
            key = f"openalex_done:{sig}:{year}"
            if complete_year and self.store is not None and self.store.get(key):
                continue
            yield from self._window(search, w_since, w_until, keep, only_listed)
            if complete_year and self.store is not None:
                self.store.set(key, "1")

    def _window(self, search: str, since: date, until: date, keep: set[str],
                only_listed: bool) -> Iterator[Item]:
        params = {
            "filter": (f"title_and_abstract.search:{search},"
                       f"from_publication_date:{since.isoformat()},"
                       f"to_publication_date:{until.isoformat()}"),
            "sort": "publication_date:desc", "per-page": PAGE, "select": SELECT, "cursor": "*",
        }
        if contact_email():
            params["mailto"] = contact_email()
        if os.environ.get("OPENALEX_API_KEY"):
            params["api_key"] = os.environ["OPENALEX_API_KEY"]
        while True:
            try:
                data = self.http.get_json(URL, params=params)
            except requests.HTTPError as exc:
                if exc.response is not None and exc.response.status_code in (402, 429):
                    raise RuntimeError(BUDGET_MSG) from exc
                if exc.response is not None and exc.response.status_code in (401, 403):
                    raise RuntimeError(AUTH_MSG) from None
                raise
            results = data.get("results") or []
            for w in results:
                yield from parse_work(w, keep, only_listed)
            nxt = (data.get("meta") or {}).get("next_cursor")
            if not results or not nxt:
                return
            params["cursor"] = nxt
