"""Utilidades comunes de NCBI E-utilities (PubMed y GEO)."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Iterator

from ..config import contact_email, ncbi_api_key
from ..http import Http

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
ESEARCH_LIMIT = 9999  # esearch no devuelve más de ~10k ids por consulta


def make_http() -> Http:
    # 3 req/s sin clave, 10 req/s con NCBI_API_KEY
    return Http(min_interval=0.11 if ncbi_api_key() else 0.36)


def base_params() -> dict:
    p = {"tool": "prostata-observatorio"}
    if contact_email():
        p["email"] = contact_email()
    if ncbi_api_key():
        p["api_key"] = ncbi_api_key()
    return p


def esearch(http, db: str, term: str, datetype: str, since: date, until: date,
            retmax: int = ESEARCH_LIMIT) -> tuple[int, list[str]]:
    params = {
        **base_params(), "db": db, "term": term, "retmode": "json", "retmax": retmax,
        "datetype": datetype,
        "mindate": since.strftime("%Y/%m/%d"), "maxdate": until.strftime("%Y/%m/%d"),
    }
    data = http.get_json(f"{EUTILS}/esearch.fcgi", params=params)
    res = data.get("esearchresult")
    if not res or "idlist" not in res:
        raise RuntimeError(f"Respuesta inesperada de esearch: {str(data)[:300]}")
    return int(res.get("count", 0)), list(res["idlist"])


def iter_id_windows(http, db: str, term: str, datetype: str, since: date, until: date,
                    limit: int = ESEARCH_LIMIT) -> Iterator[list[str]]:
    """Divide el rango de fechas por la mitad hasta que cada ventana quepa en el límite.

    Recorre primero lo más reciente, así un tope max_items se queda con lo último.
    """
    if since > until:
        return
    count, ids = esearch(http, db, term, datetype, since, until, retmax=limit)
    if count == 0:
        return
    if count <= limit or since >= until:
        yield ids
        return
    mid = since + (until - since) // 2
    yield from iter_id_windows(http, db, term, datetype, mid + timedelta(days=1), until, limit)
    yield from iter_id_windows(http, db, term, datetype, since, mid, limit)
