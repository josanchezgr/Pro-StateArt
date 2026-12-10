"""Consultas de lectura para el dashboard (filtros por palabras clave, fechas, fuentes...)."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pandas as pd

from .text import norm

DATE_EFF = "COALESCE(published, substr(first_seen, 1, 10))"  # datasets sin fecha → fecha de ingesta

SOURCE_LABELS = {
    "pubmed": "PubMed", "europepmc": "Europe PMC", "openalex": "OpenAlex",
    "acm": "ACM", "ieee": "IEEE", "jmir": "JMIR", "mdpi": "MDPI", "nature": "Nature",
    "sage": "Sage", "sciencedirect": "ScienceDirect", "scopus": "Scopus",
    "springer": "SpringerNature", "taylorfrancis": "Taylor & Francis", "wiley": "Wiley",
    "wos": "WoS", "imports": "Importado (RIS)",
    "geo": "GEO", "gdc": "GDC/TCGA", "cbioportal": "cBioPortal", "zenodo": "Zenodo",
    "demo": "Demo",
}


@dataclass(frozen=True)
class Filters:
    organ: str | None = None   # órgano/tema (columna organs); None = todos
    kinds: tuple = ()          # ('article', 'dataset'); vacío = todos
    sources: tuple = ()
    date_from: str | None = None
    date_to: str | None = None
    terms: tuple = ()          # palabras clave libres
    match_all: bool = False    # True: deben estar todas; False: basta una
    exclude: tuple = ()
    topic_terms: tuple = ()    # palabras de los temas rápidos seleccionados (OR)
    added_days: int | None = None   # solo registros agregados en los últimos N días


ORGAN_CLAUSE = "(',' || organs || ',') LIKE ?"


def _like(term: str):
    n = norm(term)
    if not n:
        return None
    # Palabras cortas (psa, mri, bph) como palabra completa; el resto, por subcadena.
    pat = f"% {n} %" if (len(n) <= 4 and " " not in n) else f"%{n}%"
    return "search_text LIKE ?", pat


def build_where(f: Filters) -> tuple[str, list]:
    clauses: list[str] = []
    params: list = []
    if f.organ:
        clauses.append(ORGAN_CLAUSE)
        params.append(f"%,{f.organ},%")
    if f.kinds:
        clauses.append(f"kind IN ({','.join('?' * len(f.kinds))})")
        params += list(f.kinds)
    if f.sources:
        clauses.append("(" + " OR ".join("(',' || sources || ',') LIKE ?" for _ in f.sources) + ")")
        params += [f"%,{s},%" for s in f.sources]
    if f.date_from:
        clauses.append(f"{DATE_EFF} >= ?")
        params.append(f.date_from)
    if f.date_to:
        clauses.append(f"{DATE_EFF} <= ?")
        params.append(f.date_to)
    if f.added_days:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=f.added_days)).strftime("%Y-%m-%dT%H:%M:%S")
        clauses.append("first_seen >= ?")
        params.append(cutoff)

    def group(terms, joiner):
        parts = [x for x in (_like(t) for t in terms) if x]
        if not parts:
            return None
        return "(" + f" {joiner} ".join(p[0] for p in parts) + ")", [p[1] for p in parts]

    for terms, joiner, negate in ((f.topic_terms, "OR", False),
                                  (f.terms, "AND" if f.match_all else "OR", False),
                                  (f.exclude, "OR", True)):
        g = group(terms, joiner)
        if g:
            clauses.append(("NOT " if negate else "") + g[0])
            params += g[1]
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def has_data(conn) -> bool:
    try:
        return conn.execute("SELECT 1 FROM items LIMIT 1").fetchone() is not None
    except Exception:
        return False


def organ_counts(conn) -> dict[str, int]:
    """Registros por órgano/tema (uno que traen dos órganos cuenta en ambos)."""
    out: Counter = Counter()
    for s, n in conn.execute("SELECT organs, COUNT(*) FROM items GROUP BY organs"):
        for x in (s or "").split(","):
            if x:
                out[x] += n
    return dict(out)


def meta(conn, organ: str | None = None) -> dict | None:
    """Fuentes, rango de fechas y última actualización (de un órgano, o de todos). None si vacío."""
    where, params = build_where(Filters(organ=organ))
    if conn.execute(f"SELECT 1 FROM items{where} LIMIT 1", params).fetchone() is None:
        return None
    srcs = Counter()
    for s, n in conn.execute(f"SELECT sources, COUNT(*) FROM items{where} GROUP BY sources", params):
        for x in s.split(","):
            srcs[x] += n
    row = conn.execute(f"SELECT MIN({DATE_EFF}) a, MAX({DATE_EFF}) b FROM items{where}",
                       params).fetchone()
    last = conn.execute(
        "SELECT MAX(finished) m FROM ingest_runs WHERE status='ok'"
        + (" AND organ=?" if organ else ""), [organ] if organ else []).fetchone()
    return {"sources": sorted(srcs), "source_counts": dict(srcs),
            "min_date": row["a"], "max_date": row["b"], "last_update": last["m"]}


def totals(conn, f: Filters) -> dict:
    where, params = build_where(f)
    row = conn.execute(
        f"SELECT COUNT(*) n, SUM(kind='article') a, SUM(kind='dataset') d FROM items{where}", params
    ).fetchone()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S")
    w2 = (where + " AND " if where else " WHERE ") + "first_seen >= ?"
    new7 = conn.execute(f"SELECT COUNT(*) FROM items{w2}", params + [cutoff]).fetchone()[0]
    return {"total": row["n"] or 0, "articles": row["a"] or 0, "datasets": row["d"] or 0, "new7": new7}


def yearly(conn, f: Filters) -> pd.DataFrame:
    # Por año y no por mes: muchos registros solo traen el año y quedan fechados el 1 de enero.
    where, params = build_where(f)
    return pd.read_sql_query(
        f"SELECT CAST(substr({DATE_EFF}, 1, 4) AS INTEGER) AS anio, kind AS tipo, COUNT(*) AS n "
        f"FROM items{where} GROUP BY anio, tipo ORDER BY anio", conn, params=params)


def keyword_key(keyword: str) -> str:
    """Iguala mayúsculas, tildes y puntuación: 'Aged, 80 and over' = 'aged 80 and over'."""
    return norm(keyword)


def by_source(conn, f: Filters) -> pd.DataFrame:
    where, params = build_where(f)
    rows = conn.execute(f"SELECT sources, COUNT(*) n FROM items{where} GROUP BY sources", params)
    c: Counter = Counter()
    for r in rows:
        for s in r["sources"].split(","):
            c[SOURCE_LABELS.get(s, s)] += r["n"]
    return pd.DataFrame(sorted(c.items(), key=lambda x: -x[1]), columns=["fuente", "n"])


def top_keywords(conn, f: Filters, stop: set[str], top: int = 25) -> pd.DataFrame:
    where, params = build_where(f)
    raw: Counter = Counter()
    for (kw,) in conn.execute(f"SELECT keywords FROM items{where}", params):
        raw.update((kw or "").split("; "))
    # Se unen las variantes ("Prostate cancer" / "prostate cancer") y se muestra la más usada.
    stop_keys = {keyword_key(s) for s in stop}
    total: Counter = Counter()
    label: dict[str, str] = {}
    for text, n in raw.most_common():
        key = keyword_key(text)
        if key and key not in stop_keys:
            total[key] += n
            label.setdefault(key, text.strip())
    return pd.DataFrame([(label[k], n) for k, n in total.most_common(top)],
                        columns=["palabra clave", "n"])


def list_items(conn, f: Filters, limit: int = 1000) -> pd.DataFrame:
    where, params = build_where(f)
    return pd.read_sql_query(
        f"SELECT id, {DATE_EFF} AS fecha, kind AS tipo, sources AS fuentes, title AS titulo, "
        f"journal AS origen, keywords AS palabras_clave, doi, url, first_seen "
        f"FROM items{where} ORDER BY fecha DESC, id DESC LIMIT ?", conn, params=params + [limit])


def filtered_ids(conn, f: Filters) -> list[int] | None:
    """Ids que cumplen los filtros; None si no hay ningún filtro activo."""
    where, params = build_where(f)
    if not where:
        return None
    return [r[0] for r in conn.execute(f"SELECT id FROM items{where}", params)]


def items_by_ids(conn, ids: list[int]) -> pd.DataFrame:
    """Filas del listado en el mismo orden que `ids` (se omiten los que ya no existen)."""
    df = pd.read_sql_query(
        f"SELECT id, {DATE_EFF} AS fecha, kind AS tipo, sources AS fuentes, title AS titulo, "
        f"journal AS origen, keywords AS palabras_clave, doi, url, first_seen "
        f"FROM items WHERE id IN ({','.join('?' * len(ids))})", conn, params=ids)
    order = {i: n for n, i in enumerate(ids)}
    return df.sort_values("id", key=lambda s: s.map(order)).reset_index(drop=True)


def get_item(conn, item_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    return dict(row) if row else None


def recent_runs(conn, n: int = 15, organ: str | None = None) -> pd.DataFrame:
    return pd.read_sql_query(
        "SELECT organ AS organo, source AS fuente, started AS inicio, finished AS fin, "
        "since AS desde, until AS hasta, n_seen AS vistos, n_new AS nuevos, status AS estado, error "
        "FROM ingest_runs" + (" WHERE organ=?" if organ else "") + " ORDER BY id DESC LIMIT ?",
        conn, params=([organ] if organ else []) + [n])
