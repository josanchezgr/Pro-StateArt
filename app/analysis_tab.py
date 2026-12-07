"""Pestaña "Análisis". Cada vista se calcula solo cuando se elige (recorren todo el corpus)."""
from __future__ import annotations

from datetime import date

import altair as alt
import numpy as np
import streamlit as st

import charts
from prostata import analytics as a
from prostata import queries as q
from prostata.db import connect
from prostata.queries import Filters

TTL = 3600   # "Refrescar datos" vacía la caché antes de ese plazo
VIEWS = ["Temas", "Palabras emergentes", "Revistas y autores", "Tipos de publicación",
         "Datasets", "Mapa semántico"]


@st.cache_data(ttl=TTL, show_spinner="Calculando…", max_entries=60)
def _query(db: str, name: str, fdict: dict, *args):
    conn = connect(db, readonly=True)
    try:
        return getattr(a, name)(conn, Filters(**fdict), *args)
    finally:
        conn.close()


@st.cache_data(ttl=TTL, show_spinner="Construyendo el mapa (puede tardar un minuto)…", max_entries=10)
def _map(db: str, fdict: dict, sample: int, k: int, stop: tuple, _index, n_vec: int):
    conn = connect(db, readonly=True)
    try:
        allowed = q.filtered_ids(conn, Filters(**fdict))
        ids, vecs = _index.sample(
            sample, None if allowed is None else np.array(allowed, dtype=np.int64))
        if len(ids) < 20:
            return None
        return a.semantic_map(conn, ids, vecs, set(stop), k)
    finally:
        conn.close()


def _topics(db, fd, topics):
    if not topics:
        st.info("No hay temas definidos en `config.yaml`.")
        return
    names = list(topics)
    matrix = _query(db, "topic_matrix", fd, topics)
    trends = a.topic_trends(matrix, names, date.today().year)

    st.subheader("Evolución de temas")
    first = int(trends["anio"].min()) if not trends.empty else 1990
    last = int(trends["anio"].max()) if not trends.empty else date.today().year
    start = max(first, 1990) if last >= 1990 else first
    st.caption(f"Porcentaje de los registros de cada año (desde {start}) que menciona el tema. "
               "Todos los paneles usan la misma escala. El año en curso está incompleto. "
               "Un registro puede pertenecer a varios temas.")
    recent = trends[trends["anio"] >= start]
    charts.small_lines(
        recent, "tema", "pct", names, "% del año",
        [alt.Tooltip("anio:Q", title="Año"), alt.Tooltip("pct:Q", format=".1f", title="%"),
         alt.Tooltip("n:Q", format=",", title="Registros")])
    charts.table_view(recent)

    st.subheader("Cruce de temas")
    st.caption("Registros que mencionan ambos temas a la vez. Las celdas claras señalan "
               "combinaciones poco estudiadas (o palabras del tema que conviene ampliar).")
    co = a.topic_cooccurrence(matrix, names)
    charts.heatmap(co, names)
    charts.table_view(co)


def _emerging(db, fd, stop):
    year = date.today().year
    df, info = _query(db, "emerging_keywords", fd, stop, year)
    st.subheader("Palabras clave emergentes")
    (a0, a1), (r0, r1) = info["antes"], info["reciente"]
    st.caption(f"Etiquetas cuyo peso creció más en {r0}–{r1} frente a {a0}–{a1}, en puntos "
               f"porcentuales de los artículos con etiquetas ({info['total_reciente']:,} y "
               f"{info['total_antes']:,}). PubMed asigna los descriptores MeSH con retraso y las "
               "fuentes usan vocabularios distintos: úsalo como pista, no como medida exacta.")
    if df.empty:
        st.info("No hay datos suficientes en los dos periodos con estos filtros.")
        return
    charts.bars(df, "palabra clave", "cambio", "Cambio (puntos porcentuales)",
                ["palabra clave", alt.Tooltip("pct_antes:Q", format=".2f", title="% antes"),
                 alt.Tooltip("pct_reciente:Q", format=".2f", title="% reciente"),
                 alt.Tooltip("n_reciente:Q", format=",", title="Artículos recientes")], fmt=".1f")
    charts.table_view(df)


def _journals_authors(db, fd):
    st.subheader("Revistas principales")
    journals = _query(db, "top_journals", fd)
    if journals.empty:
        st.caption("Sin artículos para este filtro.")
    else:
        charts.bars(journals, "revista", title="Artículos")
        charts.table_view(journals)
    st.subheader("Autores más frecuentes")
    st.caption("Se agrupan por apellido e inicial: personas distintas con el mismo nombre (muy "
               "común en apellidos como Wang o Li) se suman, y una misma persona escrita de dos "
               "formas puede quedar separada.")
    authors = _query(db, "top_authors", fd)
    if authors.empty:
        st.caption("Sin autores para este filtro.")
    else:
        charts.bars(authors, "autor", title="Artículos")
        charts.table_view(authors)


def _pub_types(db, fd):
    st.subheader("Tipos de publicación por año")
    df, covered = _query(db, "publication_types", fd, date.today().year)
    st.caption(f"Según la clasificación de PubMed, disponible en {covered:,} artículos del filtro. "
               "Cada panel tiene su propia escala. Los años recientes pueden estar sin clasificar.")
    if df.empty:
        st.info("Sin información de tipo de publicación para este filtro.")
        return
    recent = df[df["anio"] >= 1990] if (df["anio"] >= 1990).any() else df
    charts.small_lines(recent, "tipo", "n", list(a.PUB_TYPES), "Artículos",
                       [alt.Tooltip("anio:Q", title="Año"),
                        alt.Tooltip("n:Q", format=",", title="Artículos")], shared=False)
    charts.table_view(df)


def _datasets(db, fd):
    data = _query(db, "dataset_summary", fd)
    if data["repositorio"].empty:
        st.info("No hay datasets con estos filtros (revisa el filtro «Tipo»).")
        return
    repo = data["repositorio"].assign(
        repositorio=lambda d: d["repositorio"].map(lambda s: q.SOURCE_LABELS.get(s, s)))
    st.subheader("Por repositorio")
    charts.bars(repo, "repositorio", title="Datasets")
    charts.table_view(repo)
    for key, col, title in (("tipo", "tipo de dato", "Tipo de dato"),
                            ("organismo", "organismo", "Organismo")):
        st.subheader(title)
        st.caption("Solo GEO informa este dato. Un dataset puede contar en varias categorías.")
        if data[key].empty:
            st.caption("Sin datasets de GEO para este filtro.")
            continue
        charts.bars(data[key], col, title="Datasets")
        charts.table_view(data[key])


def _semantic_map(db, fd, stop, get_index):
    st.subheader("Mapa semántico")
    st.caption("Cada punto es un registro; los cercanos tienen títulos y resúmenes parecidos. "
               "Se usa una muestra aleatoria de los registros ya indexados. La posición y la "
               "distancia entre grupos alejados son orientativas.")
    c1, c2 = st.columns(2)
    sample = c1.select_slider("Registros en la muestra", [500, 1000, 2000, 3000, 4000], value=2000)
    k = c2.slider("Número de grupos", 3, 12, 8)
    try:
        index = get_index(db)
        n_vec = index.refresh()
        result = _map(db, fd, sample, k, stop, index, n_vec // 5000) if n_vec else None
    except ImportError:
        st.error("Falta una librería: `pip install -r requirements.txt`.")
        return
    if result is None:
        st.info("Todavía no hay suficientes registros indexados que cumplan los filtros.")
        return
    points, groups = result
    show_groups = st.toggle(
        "Mostrar grupos", value=True,
        help="Los grupos los arma k-means con los vectores: junta los registros parecidos. "
             "Se numeran del más grande al más pequeño y se describen con sus etiquetas más "
             "distintivas (mucho más frecuentes en el grupo que en el resto).")
    if not show_groups:
        charts.semantic_map(points, None, None)
        return
    pick = st.selectbox("Resaltar un grupo", [None] + list(groups["grupo"]),
                        format_func=lambda g: "Ninguno" if g is None else
                        f"{g}. {groups.set_index('grupo').loc[g, 'temas']}")
    charts.semantic_map(points, groups, pick)
    st.dataframe(groups[["grupo", "registros", "temas"]], hide_index=True, width="stretch")
    if pick is not None:
        charts.table_view(points[points["grupo"] == pick][["anio", "titulo"]], "Títulos del grupo")


def render(db: str, fd: dict, cfg: dict, get_index) -> None:
    view = st.segmented_control("Análisis", VIEWS, default=None, label_visibility="collapsed")
    if view is None:
        st.caption("Elige un análisis. Todos respetan los filtros de la barra lateral; la primera "
                   "vez cada uno puede tardar varios segundos.")
        return
    stop = tuple(cfg.get("keyword_stoplist", []))
    if view == "Temas":
        _topics(db, fd, cfg.get("topics", {}))
    elif view == "Palabras emergentes":
        _emerging(db, fd, set(stop))
    elif view == "Revistas y autores":
        _journals_authors(db, fd)
    elif view == "Tipos de publicación":
        _pub_types(db, fd)
    elif view == "Datasets":
        _datasets(db, fd)
    else:
        _semantic_map(db, fd, stop, get_index)
