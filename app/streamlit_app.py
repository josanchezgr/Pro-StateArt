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

import altair as alt  # noqa: E402
import numpy as np  # noqa: E402
import streamlit as st  # noqa: E402

from prostata import equations, semantic  # noqa: E402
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
def c_monthly(_db, f):
    return _run(q.monthly, f)


@st.cache_data(ttl=TTL, show_spinner=False)
def c_sources(_db, f):
    return _run(q.by_source, f)


@st.cache_data(ttl=TTL, show_spinner=False)
def c_keywords(_db, f, stop):
    return _run(q.top_keywords, f, set(stop))


@st.cache_data(ttl=TTL, show_spinner=False)
def c_list(_db, f, limit):
    return _run(q.list_items, f, limit)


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
    conn = _conn()
    try:
        item = q.get_item(conn, int(df.iloc[rows[0]]["id"]))
    finally:
        conn.close()
    if item:
        st.divider()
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
src_opts = sorted(set(meta["sources"]) | (set(q.SOURCE_LABELS) - {"demo", "imports"}),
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

tab_sum, tab_list, tab_sem, tab_eq, tab_ops = st.tabs(
    ["Resumen", "Listado", "Búsqueda semántica", "Ecuación de búsqueda", "Estado de la ingesta"])

# ---------- resumen ----------
with tab_sum:
    mdf = c_monthly(DB, fd)
    if not mdf.empty:
        st.subheader("Publicaciones por mes")
        chart = alt.Chart(mdf).mark_bar().encode(
            x=alt.X("mes:T", title=None),
            y=alt.Y("n:Q", title="Registros"),
            color=alt.Color("tipo:N", title="Tipo",
                            scale=alt.Scale(domain=["article", "dataset"],
                                            range=["#2a6f97", "#e07a1f"])),
            tooltip=["mes:T", "tipo:N", "n:Q"],
        ).properties(height=260)
        st.altair_chart(chart, width="stretch")

    cl, cr = st.columns([3, 2])
    with cl:
        st.subheader("Palabras clave más frecuentes")
        kdf = c_keywords(DB, fd, tuple(x.lower() for x in cfg.get("keyword_stoplist", [])))
        if kdf.empty:
            st.caption("Sin etiquetas para este filtro.")
        else:
            st.altair_chart(alt.Chart(kdf).mark_bar(color="#2a6f97").encode(
                y=alt.Y("palabra clave:N", sort="-x", title=None),
                x=alt.X("n:Q", title="Registros"),
                tooltip=["palabra clave", "n"]).properties(height=520), width="stretch")
    with cr:
        st.subheader("Por fuente")
        sdf = c_sources(DB, fd)
        st.altair_chart(alt.Chart(sdf).mark_bar(color="#6a994e").encode(
            y=alt.Y("fuente:N", sort="-x", title=None), x=alt.X("n:Q", title="Registros"),
            tooltip=["fuente", "n"]).properties(height=260), width="stretch")

# ---------- listado ----------
with tab_list:
    LIMIT = 1000
    ldf = c_list(DB, fd, LIMIT)
    if tot["total"] > LIMIT:
        st.caption(f"Mostrando los {LIMIT:,} más recientes de {tot['total']:,}. Afina los filtros para ver el resto.")
    results_table(ldf, key="listado", file_prefix="prostata")

# ---------- búsqueda semántica ----------
with tab_sem:
    st.write("Describe lo que buscas, en español o en inglés. Se ordenan los registros por "
             "parecido de significado, respetando los filtros de la barra lateral.")
    with st.form("semantica", border=False):
        question = st.text_input("Consulta", placeholder="predicción de recurrencia bioquímica "
                                                         "a partir de resonancia magnética")
        top_n = st.select_slider("Cuántos resultados", [20, 50, 100, 200], value=50)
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
                    # La clave cambia con la consulta para no arrastrar la fila seleccionada.
                    results_table(sdf_hits, key=f"sem_{abs(hash((question, top_n, str(fd))))}",
                                  file_prefix="prostata_semantica")
    except ImportError:
        st.error("Faltan las librerías de la búsqueda semántica: `pip install -r requirements.txt`.")

# ---------- ecuación de búsqueda ----------
with tab_eq:
    st.write("Una sola ecuación (se edita en `config.yaml`, sección `search`) traducida a la "
             "sintaxis de cada base. Cópiala para búsquedas manuales o para reproducir la revisión.")
    for e in equations.all_equations(cfg):
        with st.expander(e["label"]):
            st.code(e["equation"], language=None, wrap_lines=True)
            if e["note"]:
                st.caption(e["note"])

# ---------- operación ----------
with tab_ops:
    st.write("Últimas ejecuciones del worker de ingesta:")
    st.dataframe(c_runs(DB), hide_index=True, width="stretch")
