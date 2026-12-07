"""Datos para la pestaña "Análisis". Todas las funciones respetan los filtros del dashboard."""
from __future__ import annotations

import json
import re
from collections import Counter

import numpy as np
import pandas as pd

from .queries import DATE_EFF, Filters, _like, build_where, keyword_key
from .text import norm

YEAR = f"CAST(substr({DATE_EFF}, 1, 4) AS INTEGER)"

PUB_TYPES = {   # etiqueta → condición sobre los "publication types" de PubMed
    "Ensayo clínico": lambda t: any(x.startswith("Clinical Trial") or x == "Randomized Controlled Trial"
                                    for x in t),
    "Ensayo aleatorizado": lambda t: "Randomized Controlled Trial" in t,
    "Revisión": lambda t: "Review" in t,
    "Revisión sistemática": lambda t: "Systematic Review" in t,
    "Metaanálisis": lambda t: "Meta-Analysis" in t,
    "Estudio observacional": lambda t: "Observational Study" in t,
    "Reporte de caso": lambda t: "Case Reports" in t,
}


def _where(f: Filters, *extra: str) -> tuple[str, list]:
    where, params = build_where(f)
    for clause in extra:
        where += (" AND " if where else " WHERE ") + clause
    return where, params


# ---------- temas ----------
def topic_matrix(conn, f: Filters, topics: dict[str, list]) -> pd.DataFrame:
    """Registros por año y combinación de temas (columnas t0..tN en 0/1). Un solo recorrido."""
    flags, flag_params = [], []
    for i, words in enumerate(topics.values()):
        parts = [x for x in (_like(str(w)) for w in words) if x]
        # instr es mucho más rápido que LIKE y equivale aquí: search_text ya está normalizado.
        cond = " OR ".join("instr(search_text, ?) > 0" for _ in parts) or "0"
        flags.append(f"({cond}) AS t{i}")
        flag_params += [p[1].strip("%") for p in parts]
    where, params = _where(f)
    cols = ", ".join(f"t{i}" for i in range(len(topics)))
    return pd.read_sql_query(
        f"SELECT {YEAR} AS anio, {', '.join(flags)}, COUNT(*) AS n FROM items{where} "
        f"GROUP BY anio, {cols}", conn, params=flag_params + params)


def topic_trends(m: pd.DataFrame, names: list[str], max_year: int) -> pd.DataFrame:
    """Porcentaje de los registros de cada año que menciona cada tema."""
    m = m[m["anio"] <= max_year]
    total = m.groupby("anio")["n"].sum()
    out = []
    for i, name in enumerate(names):
        hit = m[m[f"t{i}"] == 1].groupby("anio")["n"].sum().reindex(total.index, fill_value=0)
        out.append(pd.DataFrame({"anio": total.index, "tema": name, "n": hit.values,
                                 "total": total.values, "pct": 100 * hit.values / total.values}))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(
        columns=["anio", "tema", "n", "total", "pct"])


def topic_cooccurrence(m: pd.DataFrame, names: list[str]) -> pd.DataFrame:
    """Registros que mencionan a la vez cada par de temas distintos."""
    out = []
    for i, a in enumerate(names):
        base = int(m.loc[m[f"t{i}"] == 1, "n"].sum())
        for j, b in enumerate(names):
            if i == j:
                continue
            both = int(m.loc[(m[f"t{i}"] == 1) & (m[f"t{j}"] == 1), "n"].sum())
            out.append((a, b, both, base, 100 * both / base if base else 0.0))
    return pd.DataFrame(out, columns=["tema_a", "tema_b", "n", "total_a", "pct_de_a"])


# ---------- palabras clave, revistas, autores ----------
def emerging_keywords(conn, f: Filters, stop: set[str], max_year: int, window: int = 3,
                      top: int = 20, min_count: int | None = None) -> tuple[pd.DataFrame, dict]:
    """Etiquetas cuyo peso creció más: últimos `window` años frente a los `window` anteriores."""
    recent = (max_year - window + 1, max_year)
    before = (recent[0] - window, recent[0] - 1)
    where, params = _where(f, "kind='article'", "keywords != ''",
                           f"{YEAR} BETWEEN {before[0]} AND {recent[1]}")
    counts = [Counter(), Counter()]   # [antes, reciente]
    totals = [0, 0]
    label: dict[str, str] = {}
    stop_keys = {keyword_key(s) for s in stop}
    for year, kws in conn.execute(f"SELECT {YEAR}, keywords FROM items{where}", params):
        w = int(year >= recent[0])
        totals[w] += 1
        seen = {}
        for k in kws.split("; "):
            seen.setdefault(keyword_key(k), k.strip())
        for key, text in seen.items():
            if key and key not in stop_keys:
                counts[w][key] += 1
                label.setdefault(key, text)
    info = {"antes": before, "reciente": recent, "total_antes": totals[0], "total_reciente": totals[1]}
    cols = ["palabra clave", "pct_antes", "pct_reciente", "cambio", "n_antes", "n_reciente"]
    if not all(totals):
        return pd.DataFrame(columns=cols), info
    floor = min_count if min_count is not None else max(5, min(50, totals[1] // 1000))
    rows = []
    for key, n in counts[1].items():
        if n < floor:
            continue
        a, b = 100 * counts[0][key] / totals[0], 100 * n / totals[1]
        if b > a:
            rows.append((label[key], a, b, b - a, counts[0][key], n))
    rows.sort(key=lambda r: -r[3])
    return pd.DataFrame(rows[:top], columns=cols), info


def top_journals(conn, f: Filters, top: int = 20) -> pd.DataFrame:
    where, params = _where(f, "kind='article'", "journal != ''")
    rows = conn.execute(
        f"SELECT journal, COUNT(*) AS n FROM items{where} GROUP BY journal ORDER BY n DESC", params)
    total: Counter = Counter()
    label: dict[str, str] = {}   # se muestra la variante más usada
    for name, n in rows:
        key = norm(name) or name
        total[key] += n
        label.setdefault(key, name)
    return pd.DataFrame([(label[k], n) for k, n in total.most_common(top)], columns=["revista", "n"])


def split_authors(text: str) -> list[str]:
    """Normaliza a 'Apellido I' los formatos de PubMed, Europe PMC y OpenAlex."""
    if not text:
        return []
    names = text.split(";") if ";" in text else text.split(",")
    out = []
    for raw in names:
        parts = re.sub(r"\bet al\b\.?", "", raw).strip().rstrip(".").split()
        if len(parts) < 2:
            continue
        last = parts[-1].replace(".", "").replace("-", "")
        if len(last) <= 3 and last.isalpha() and last.isupper():      # "Zhang JW"
            surname, initial = " ".join(parts[:-1]), last[0]
        else:                                                         # "Jia W. Zhang"
            surname, initial = parts[-1], parts[0][0]
        out.append(f"{surname.title() if surname.isupper() else surname} {initial.upper()}")
    return out


def top_authors(conn, f: Filters, top: int = 20) -> pd.DataFrame:
    where, params = _where(f, "kind='article'", "authors != ''")
    count: Counter = Counter()
    label: dict[str, str] = {}
    for (text,) in conn.execute(f"SELECT authors FROM items{where}", params):
        seen = {}
        for name in split_authors(text):
            seen.setdefault(norm(name), name)
        count.update(seen.keys())
        for key, name in seen.items():
            label.setdefault(key, name)
    return pd.DataFrame([(label[k], n) for k, n in count.most_common(top)], columns=["autor", "n"])


# ---------- tipos de publicación y datasets ----------
def publication_types(conn, f: Filters, max_year: int) -> tuple[pd.DataFrame, int]:
    """Artículos por año y tipo. Devuelve también cuántos artículos traen el dato (PubMed)."""
    where, params = _where(f, "kind='article'", f"{YEAR} <= {int(max_year)}")
    rows = conn.execute(
        f"SELECT {YEAR} AS y, json_extract(extra, '$.pub_types') AS t, COUNT(*) FROM items{where} "
        f"GROUP BY y, t", params)
    count: Counter = Counter()
    covered = 0
    for year, raw, n in rows:
        if not raw:
            continue
        covered += n
        types = json.loads(raw)
        for name, match in PUB_TYPES.items():
            if match(types):
                count[(year, name)] += n
    df = pd.DataFrame([(y, t, n) for (y, t), n in sorted(count.items())], columns=["anio", "tipo", "n"])
    return df, covered


def dataset_summary(conn, f: Filters, top: int = 12) -> dict[str, pd.DataFrame]:
    where, params = _where(f, "kind='dataset'")
    rows = conn.execute(
        f"SELECT sources, json_extract(extra, '$.gdstype') AS g, json_extract(extra, '$.taxon') AS t "
        f"FROM items{where}", params)
    repo, types, organisms = Counter(), Counter(), Counter()
    for sources, gds, taxon in rows:
        repo.update(sources.split(","))
        if gds:
            types.update(set(json.loads(gds)))
        if taxon:
            organisms.update({t.strip() for t in re.split(r"[;,]", taxon) if t.strip()})
    frame = lambda c, col: pd.DataFrame(c.most_common(top), columns=[col, "n"])  # noqa: E731
    return {"repositorio": frame(repo, "repositorio"), "tipo": frame(types, "tipo de dato"),
            "organismo": frame(organisms, "organismo")}


# ---------- mapa semántico ----------
def semantic_map(conn, ids: np.ndarray, vecs: np.ndarray, stop: set[str], k: int = 8,
                 seed: int = 0) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Proyecta los vectores a 2D (t-SNE), los agrupa (k-means) y describe cada grupo."""
    from sklearn.cluster import KMeans            # importación diferida: solo para el mapa
    from sklearn.decomposition import PCA
    from sklearn.manifold import TSNE

    n = len(ids)
    k = min(k, max(2, n // 10))
    reduced = PCA(n_components=min(50, n - 1, vecs.shape[1]), random_state=seed).fit_transform(vecs)
    labels = KMeans(n_clusters=k, n_init=10, random_state=seed).fit_predict(reduced)
    xy = TSNE(n_components=2, perplexity=min(30, (n - 1) / 3), init="pca",
              random_state=seed).fit_transform(reduced)
    return _describe_groups(conn, ids, labels, xy, stop)


def _describe_groups(conn, ids: np.ndarray, labels: np.ndarray, xy: np.ndarray,
                     stop: set[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Puntos (id, x, y, grupo, titulo, anio) y grupos descritos por sus etiquetas distintivas."""
    n = len(ids)
    marks = ",".join("?" * n)
    meta = {r[0]: r[1:] for r in conn.execute(
        f"SELECT id, title, {YEAR}, keywords FROM items WHERE id IN ({marks})", [int(i) for i in ids])}
    # Grupos numerados del más grande al más pequeño.
    order = {old: new for new, (old, _) in enumerate(Counter(labels.tolist()).most_common(), 1)}
    points = pd.DataFrame(
        [(int(i), float(x), float(y), order[int(g)], meta[int(i)][0], meta[int(i)][1])
         for i, g, (x, y) in zip(ids, labels, xy) if int(i) in meta],
        columns=["id", "x", "y", "grupo", "titulo", "anio"])

    stop_keys = {keyword_key(s) for s in stop}
    overall: Counter = Counter()
    per: dict[int, Counter] = {g: Counter() for g in order.values()}
    label: dict[str, str] = {}
    for i, g in zip(ids, labels):
        kws = (meta.get(int(i), ("", 0, ""))[2] or "").split("; ")
        keys = {keyword_key(x): x.strip() for x in kws}
        for key, text in keys.items():
            if key and key not in stop_keys:
                overall[key] += 1
                per[order[int(g)]][key] += 1
                label.setdefault(key, text)
    sizes = points["grupo"].value_counts().to_dict()
    groups = []
    for g in sorted(per):
        size = sizes.get(g, 0)
        if not size:
            continue
        # Distintivas: mucho más frecuentes en el grupo que en el conjunto.
        score = {key: c / size - overall[key] / n for key, c in per[g].items() if c >= 2}
        words = [label[key] for key in sorted(score, key=score.get, reverse=True)[:4]]
        part = points[points["grupo"] == g]
        groups.append((g, size, " · ".join(words) or "(sin etiquetas)",
                       float(part["x"].median()), float(part["y"].median())))
    return points, pd.DataFrame(groups, columns=["grupo", "registros", "temas", "x", "y"])


def results_map(conn, ids: np.ndarray, vecs: np.ndarray, sims: np.ndarray, stop: set[str],
                k: int = 4, seed: int = 0, inner: float = 0.15) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Mapa solo de los resultados de una búsqueda, con la consulta en el origen (0, 0).

    - Distancia al origen: sale de la similitud con la consulta, así que el orden es exacto
      (el más parecido, el más cercano). Se reparte entre `inner` y 1 para aprovechar el
      espacio: todos los resultados están a distancias muy parecidas de la consulta.
    - Dirección: la de cada resultado en las dos direcciones principales (PCA) de los
      resultados, así los parecidos entre sí quedan del mismo lado.
    Los resultados se agrupan por subtema con k-means.
    """
    from sklearn.cluster import KMeans            # importación diferida: solo para el mapa

    vecs = vecs.astype(np.float64)
    sims = np.asarray(sims, dtype=np.float64)
    centered = vecs - vecs.mean(axis=0)
    _, _, vt = np.linalg.svd(centered, full_matrices=False)
    flat = centered @ vt[:2].T                    # PCA: las dos direcciones principales
    angle = np.arctan2(flat[:, 1], flat[:, 0])
    spread = sims.max() - sims.min()
    radius = inner + (1 - inner) * ((sims.max() - sims) / spread if spread > 0 else 0.5)
    xy = np.column_stack([radius * np.cos(angle), radius * np.sin(angle)])
    k = min(k, max(1, len(ids) // 8))
    labels = (KMeans(n_clusters=k, n_init=10, random_state=seed).fit_predict(vecs) if k > 1
              else np.zeros(len(ids), dtype=int))
    return _describe_groups(conn, ids, labels, xy, stop)

