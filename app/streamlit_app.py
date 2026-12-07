"""Dashboard dinámico de artículos y datasets de próstata.

Lee la base SQLite que mantiene el worker. Los resultados se cachean 5 minutos:
cuando el worker agrega algo nuevo, aparece solo en la siguiente recarga.
"""
from __future__ import annotations

import sys
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

import analysis_tab  # noqa: E402
import charts  # noqa: E402
from prostata import analytics, semantic  # noqa: E402
from prostata import queries as q  # noqa: E402
from prostata.config import get_db_path, load_config  # noqa: E402
from prostata.db import connect  # noqa: E402
from prostata.queries import Filters  # noqa: E402

TTL = 300
KIND_LABELS = {"Artículos": "article", "Datasets": "dataset"}
KIND_NAMES = {"article": "Artículo", "dataset": "Dataset"}

st.set_page_config(page_title="Observatorio de próstata", page_icon="🔬", layout="wide")
cfg = load_config()
DB = get_db_path()


# ---------- acceso a datos (cacheado) ----------
def _conn():
    return connect(DB, readonly=True)


@st.cache_data(ttl=TTL, show_spinner=False)
def c_meta(_db: str):
    conn = _conn()
    try:
        return q.meta(conn) if q.has_data(conn) else None
    finally:
        conn.close()


def _run(fn, fdict: dict, *args):
    conn = _conn()
    try:
        return fn(conn, Filters(**fdict), *args)
    finally:
        conn.close()


@st.cache_data(ttl=TTL, show_spinner=False)
def c_totals(_db, f):
    return _run(q.totals, f)


@st.cache_data(ttl=TTL, show_spinner=False)
def c_yearly(_db, f):
    return _run(q.yearly, f)


@st.cache_data(ttl=TTL, show_spinner=False)
def c_sources(_db, f):
    return _run(q.by_source, f)


@st.cache_data(ttl=TTL, show_spinner=False)
def c_keywords(_db, f, stop):
    return _run(q.top_keywords, f, set(stop))


@st.cache_data(ttl=TTL, show_spinner=False)
def c_runs(_db):
    conn = _conn()
    try:
        return q.recent_runs(conn)
    finally:
        conn.close()


# ---------- búsqueda semántica ----------
@st.cache_resource(show_spinner="Cargando el modelo…")
def embedder():
    return semantic.E5Embedder()


@st.cache_resource(show_spinner="Cargando vectores…")
def vector_index(db: str):
    return semantic.VectorIndex(semantic.embeddings_path(db))


@st.cache_data(ttl=TTL, show_spinner=False, max_entries=100)
def c_semantic(db, f, question, top, n_vec):   # n_vec invalida la caché al crecer el índice
    ids = _run(q.filtered_ids, f)
    allowed = None if ids is None else np.array(ids, dtype=np.int64)
    return vector_index(db).search(embedder().query(question), top, allowed)


@st.cache_data(ttl=TTL, show_spinner="Dibujando el mapa de la búsqueda…", max_entries=30)
def c_results_map(hits: tuple, n_vec: int):
    sim = dict(hits)
    ids, vecs = vector_index(DB).vectors_for([i for i, _ in hits])
    conn = _conn()
    try:
        return analytics.results_map(conn, ids, vecs, np.array([sim[int(i)] for i in ids]),
                                     set(cfg.get("keyword_stoplist", [])))
    finally:
        conn.close()


def search_map(question: str, hits: list[tuple[int, float]], n_vec: int, key: str):
    """Mapa de los resultados alrededor de la consulta. Clic = ficha del registro."""
    if len(hits) < 3:
        return
    points, groups = c_results_map(tuple(hits), n_vec)
    rank = {i: n for n, (i, _) in enumerate(hits, 1)}
    sim = dict(hits)
    points = points.assign(puesto=points["id"].map(rank), similitud=points["id"].map(sim))

    show_groups = st.toggle(
        "Mostrar subtemas", value=False, key=f"grupos_{key}",
        help="k-means reparte los resultados en grupos de registros parecidos entre sí; cada "
             "grupo se describe con sus etiquetas más distintivas (las que aparecen mucho más en "
             "ese grupo que en el resto de los resultados). Es una ayuda automática, no una "
             "clasificación oficial.")
    st.caption(
        f"Solo los {len(points)} resultados alrededor de tu consulta (rombo naranja). "
        "**Cuanto más cerca del rombo, más parecido a la consulta**: el orden de distancia es "
        "exactamente el de la similitud (escala ampliada, porque todos están a distancias muy "
        "parecidas). La dirección agrupa los resultados parecidos entre sí, así que cada subtema "
        "queda de un lado. **Haz clic en un punto** para ver su ficha "
        "(doble clic para quitar la selección).")
    event = charts.results_map(points, groups if show_groups else None,
                               {"x": 0.0, "y": 0.0, "consulta": question}, f"map_{key}")
    if show_groups:
        st.dataframe(groups[["grupo", "registros", "temas"]].rename(
            columns={"grupo": "Subtema", "registros": "Resultados", "temas": "Etiquetas distintivas"}),
            hide_index=True, width="stretch")
    sel = (event.selection.get(charts.QUERY_PICK) if event and event.selection else None) or []
    if not sel or sel[0].get("id") is None:
        st.caption("Haz clic en un punto del mapa para ver su ficha.")
        return
    pid = int(sel[0]["id"])
    with st.container(border=True):
        show_item(pid, f"Resultado n.º {rank[pid]} · similitud {sim[pid]:.3f}")


# ---------- tabla de resultados con detalle ----------
def results_table(df, key: str, file_prefix: str):
    view = df.copy()
    view["tipo"] = view["tipo"].map(KIND_NAMES)
    view["fuentes"] = view["fuentes"].map(
        lambda s: ", ".join(q.SOURCE_LABELS.get(x, x) for x in s.split(",")))
    cols = ["fecha", "tipo", "fuentes", "titulo", "origen", "url"]
    if "similitud" in view:
        cols = ["similitud"] + cols
    event = st.dataframe(
        view[cols], key=f"tabla_{key}",
        hide_index=True, width="stretch", height=480,
        on_select="rerun", selection_mode="single-row",
        column_config={
            "similitud": st.column_config.NumberColumn("Similitud", format="%.3f", width="small"),
            "fecha": st.column_config.TextColumn("Fecha", width="small"),
            "tipo": st.column_config.TextColumn("Tipo", width="small"),
            "fuentes": st.column_config.TextColumn("Fuente", width="small"),
            "titulo": st.column_config.TextColumn("Título", width="large"),
            "origen": st.column_config.TextColumn("Revista / repositorio"),
            "url": st.column_config.LinkColumn("Enlace", display_text="Abrir", width="small"),
        },
    )
    st.download_button(
        "⬇ Descargar listado (CSV)",
        df.drop(columns=["id"]).to_csv(index=False).encode("utf-8-sig"),
        file_name=f"{file_prefix}_{datetime.now():%Y%m%d}.csv", mime="text/csv",
        key=f"csv_{key}")

    rows = event.selection.rows if event and event.selection else []
    if not rows or rows[0] >= len(df):
        st.caption("Selecciona una fila para ver el resumen.")
        return
    st.divider()
    show_item(int(df.iloc[rows[0]]["id"]))


def show_item(item_id: int, extra: str = "") -> None:
    """Ficha de un registro: título, datos, resumen, etiquetas y enlaces."""
    conn = _conn()
    try:
        item = q.get_item(conn, item_id)
    finally:
        conn.close()
    if item:
        if extra:
            st.caption(extra)
        st.markdown(f"### {item['title']}")
        st.caption(" · ".join(x for x in [
            KIND_NAMES.get(item["kind"], ""), item.get("journal") or "",
            item.get("published") or "", (item.get("authors") or "")[:150]] if x))
        st.write(item.get("abstract") or "_Sin resumen disponible._")
        if item.get("keywords"):
            st.markdown("**Etiquetas:** " + item["keywords"])
        links = [f"[Abrir]({item['url']})"] if item.get("url") else []
        if item.get("doi"):
            links.append(f"[DOI](https://doi.org/{item['doi']})")
        st.markdown(" · ".join(links))


# ---------- estado inicial ----------
if not Path(DB).exists():
    st.title("🔬 Observatorio de próstata")
    st.warning(f"Todavía no existe la base de datos ({DB}). Ejecuta la ingesta: "
               "`python -m prostata.ingest` (o espera al worker de Docker).")
    st.stop()

meta = c_meta(DB)
if meta is None:
    st.title("🔬 Observatorio de próstata")
    st.info("La base está vacía. La carga inicial puede tardar varios minutos; "
            "recarga esta página cuando el worker avance.")
    st.stop()

# ---------- barra lateral: filtros ----------
sb = st.sidebar
sb.header("Filtros")
if sb.button("↻ Refrescar datos", width="stretch"):
    st.cache_data.clear()
    st.rerun()

kinds_sel = sb.multiselect("Tipo", list(KIND_LABELS), default=list(KIND_LABELS))
# Todas las fuentes conocidas (aunque aún no tengan datos) + cualquier carpeta de imports/.
counts = meta["source_counts"]
# OpenAlex no aparece: sus registros se guardan con el nombre de la editorial. WoS solo llega
# con archivos importados a mano; si los hay, entra por meta["sources"].
src_opts = sorted(set(meta["sources"]) | (set(q.SOURCE_LABELS) - {"demo", "imports", "openalex", "wos"}),
                  key=lambda s: (-counts.get(s, 0), q.SOURCE_LABELS.get(s, s)))
src_sel = sb.multiselect("Fuente", src_opts, default=[],
                         format_func=lambda s: f"{q.SOURCE_LABELS.get(s, s)} ({counts.get(s, 0):,})",
                         placeholder="Todas",
                         help="Entre paréntesis, cuántos registros hay de cada fuente. "
                              "Con (0) aún no se ha descargado nada de esa fuente.")
topics = cfg.get("topics", {})
topic_sel = sb.multiselect("Temas rápidos", list(topics), placeholder="Todos",
                           help="Coincide con cualquiera de las palabras del tema (ver config.yaml).")
raw_terms = sb.text_input("Palabras clave", placeholder="gleason, deep learning, PSMA",
                          help="Sepáralas con comas. Busca en título, resumen y etiquetas. "
                               "Un corpus mayormente en inglés: usa términos en inglés.")
match_mode = sb.radio("Coincidir con", ["Cualquiera", "Todas"], horizontal=True)
raw_excl = sb.text_input("Excluir", placeholder="review, rat")

ymin = max(1800, int(meta["min_date"][:4]))
ymax = int(meta["max_date"][:4])
if ymin < ymax:
    y0, y1 = sb.slider("Años de publicación", ymin, ymax, (ymin, ymax),
                       help="Desliza los extremos. Con el rango completo no se filtra por fecha.")
else:
    y0, y1 = ymin, ymax
# Con el rango completo no se aplica filtro de fecha (así entra cualquier fecha).
d_from = None if y0 == ymin else f"{y0}-01-01"
d_to = None if y1 == ymax else f"{y1}-12-31"
added = sb.selectbox("Agregados al sistema", ["Cualquier momento", "Últimos 7 días", "Últimos 30 días"])
split = lambda s: tuple(t.strip() for t in s.split(",") if t.strip())  # noqa: E731
f = Filters(
    kinds=tuple(KIND_LABELS[k] for k in kinds_sel),
    sources=tuple(src_sel),
    date_from=d_from, date_to=d_to,
    terms=split(raw_terms), match_all=(match_mode == "Todas"), exclude=split(raw_excl),
    topic_terms=tuple(w for t in topic_sel for w in topics[t]),
    added_days={"Últimos 7 días": 7, "Últimos 30 días": 30}.get(added),
)
fd = asdict(f)

# ---------- cabecera y KPIs ----------
st.title("🔬 Observatorio de próstata")
last = meta["last_update"]
st.caption(f"Última actualización automática: {last.replace('T', ' ')} UTC" if last
           else "Aún sin ejecuciones completas.")

tot = c_totals(DB, fd)
k1, k2, k3, k4 = st.columns(4)
k1.metric("Resultados", f"{tot['total']:,}")
k2.metric("Artículos", f"{tot['articles']:,}")
k3.metric("Datasets", f"{tot['datasets']:,}")
k4.metric("Agregados en 7 días", f"{tot['new7']:,}")

if tot["total"] == 0:
    msg = "Ningún registro coincide con los filtros."
    empty = [q.SOURCE_LABELS.get(s, s) for s in src_sel if counts.get(s, 0) == 0]
    if empty:
        msg += (f" Todavía no hay registros de **{', '.join(empty)}**: el worker aún no los descarga "
                "o esa fuente falló. Mira la tabla de abajo.")
    st.info(msg)
    st.caption("Los filtros se combinan con AND: tipo, fuente, tema, palabras clave, "
               "exclusiones, años y fecha de ingreso deben cumplirse a la vez.")
    st.dataframe(c_runs(DB), hide_index=True, width="stretch")
    st.stop()

tab_sem, tab_sum, tab_an = st.tabs(["🔎 Preguntar", "Resumen", "Análisis"])

# ---------- resumen ----------
with tab_sum:
    ydf = c_yearly(DB, fd)
    if not ydf.empty:
        st.subheader("Publicaciones por año")
        this_year = date.today().year
        future = int(ydf.loc[ydf["anio"] > this_year, "n"].sum())
        st.caption(f"{this_year} está incompleto."
                   + (f" No se muestran {future:,} registros fechados después de {this_year} "
                      "(números de revista adelantados o errores de la fuente)." if future else ""))
        charts.yearly(ydf, this_year)
        charts.table_view(ydf)

    cl, cr = st.columns([3, 2])
    with cl:
        st.subheader("Palabras clave más frecuentes")
        kdf = c_keywords(DB, fd, tuple(cfg.get("keyword_stoplist", [])))
        if kdf.empty:
            st.caption("Sin etiquetas para este filtro.")
        else:
            charts.bars(kdf, "palabra clave")
            charts.table_view(kdf)
    with cr:
        st.subheader("Por fuente")
        sdf = c_sources(DB, fd)
        charts.bars(sdf, "fuente")
        charts.table_view(sdf)

# ---------- análisis ----------
with tab_an:
    analysis_tab.render(DB, fd, cfg, vector_index)

# ---------- búsqueda semántica ----------
with tab_sem:
    st.write("Describe lo que buscas, en español o en inglés. Se ordenan los registros por "
             "parecido de significado, respetando los filtros de la barra lateral.")
    with st.form("semantica", border=False):
        question = st.text_input("Consulta", placeholder="predicción de recurrencia bioquímica "
                                                         "a partir de resonancia magnética")
        top_n = st.slider("Cuántos resultados", 10, 200, 50, step=10)
        st.form_submit_button("Buscar", type="primary")
    try:
        index = vector_index(DB)
        n_vec = index.refresh()
        total_items = sum(c_totals(DB, asdict(Filters()))[k] for k in ("articles", "datasets"))
        if n_vec == 0:
            st.info("Todavía no hay vectores. El indexador los genera en segundo plano "
                    "(`docker compose logs -f indexer`).")
        else:
            if n_vec < total_items:
                st.warning(f"Indexación en curso: se busca en {n_vec:,} de {total_items:,} registros "
                           "(los más recientes primero).")
            else:
                st.caption(f"{n_vec:,} registros indexados.")
            if question.strip():
                with st.spinner("Buscando…"):
                    hits = c_semantic(DB, fd, question.strip(), top_n, n_vec)
                if not hits:
                    st.info("Ningún registro indexado cumple los filtros.")
                else:
                    conn = _conn()
                    try:
                        sdf_hits = q.items_by_ids(conn, [i for i, _ in hits])
                    finally:
                        conn.close()
                    sdf_hits.insert(0, "similitud", sdf_hits["id"].map(dict(hits)).round(3))
                    st.caption("La similitud solo sirve para ordenar: siempre aparecen resultados, "
                               "aunque ninguno trate exactamente el tema.")
                    # La clave cambia con la consulta para no arrastrar la selección anterior.
                    qkey = f"sem_{abs(hash((question, top_n, str(fd))))}"
                    st.subheader("Tus resultados en el espacio del modelo")
                    try:
                        search_map(question.strip(), hits, n_vec, qkey)
                    except ImportError:
                        st.caption("El mapa necesita scikit-learn: `pip install -r requirements.txt`.")
                    st.subheader("Resultados")
                    results_table(sdf_hits, key=qkey, file_prefix="prostata_semantica")
    except ImportError:
        st.error("Faltan las librerías de la búsqueda semántica: `pip install -r requirements.txt`.")
