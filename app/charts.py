"""Gráficas del dashboard (Altair). Una serie = un color; el color solo distingue identidades."""
from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

BLUE, ORANGE, MUTED = "#257de0", "#f47230", "#9aa3ad"
# Rampa de un solo tono para magnitudes (claro = poco, oscuro = mucho).
SEQUENTIAL = ["#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"]


def table_view(df: pd.DataFrame, label: str = "Ver datos") -> None:
    with st.expander(label):
        st.dataframe(df, hide_index=True, width="stretch")


def show(chart) -> None:
    st.altair_chart(chart, width="stretch")


def bars(df: pd.DataFrame, category: str, value: str = "n", title: str = "Registros",
         tooltip: list | None = None, row: int = 24, fmt: str = ",d") -> None:
    """Barras horizontales ordenadas, una sola serie."""
    show(alt.Chart(df).mark_bar(color=BLUE, cornerRadiusEnd=4, height={"band": 0.7}).encode(
        y=alt.Y(f"{category}:N", sort="-x", title=None, axis=alt.Axis(labelLimit=320, labelOverlap=False)),
        x=alt.X(f"{value}:Q", title=title, axis=alt.Axis(format=fmt)),
        tooltip=tooltip or [category, alt.Tooltip(f"{value}:Q", format=fmt, title=title)],
    ).properties(height=max(120, row * len(df)) + 60))


def yearly(df: pd.DataFrame, max_year: int) -> None:
    """Registros por año, apilados por tipo."""
    data = df[df["anio"] <= max_year].assign(tipo=lambda d: d["tipo"].map(
        {"article": "Artículos", "dataset": "Datasets"}))
    show(alt.Chart(data).mark_bar(stroke="white", strokeWidth=0.3).encode(
        x=alt.X("anio:O", title=None, axis=alt.Axis(
            labelAngle=0, labelOverlap=True, values=list(range(1800, max_year + 1, 10)))),
        y=alt.Y("n:Q", title="Registros"),
        color=alt.Color("tipo:N", title="Tipo", legend=alt.Legend(orient="top"),
                        scale=alt.Scale(domain=["Artículos", "Datasets"], range=[BLUE, ORANGE])),
        order=alt.Order("tipo:N"),
        tooltip=[alt.Tooltip("anio:O", title="Año"), "tipo:N",
                 alt.Tooltip("n:Q", format=",", title="Registros")],
    ).properties(height=280))


def small_lines(df: pd.DataFrame, panel: str, value: str, panels: list[str], y_title: str,
                tooltip: list, columns: int = 2, shared: bool = True) -> None:
    """Un panel por serie: se comparan sin necesitar ocho colores."""
    top = float(df[value].max() or 1)
    cols = st.columns(columns)
    for i, name in enumerate(panels):
        part = df[df[panel] == name]
        with cols[i % columns]:
            st.markdown(f"**{name}**")
            if part.empty:
                st.caption("Sin datos para este filtro.")
                continue
            y = alt.Y(f"{value}:Q", title=y_title,
                      scale=alt.Scale(domain=[0, top]) if shared else alt.Scale(zero=True))
            base = alt.Chart(part).encode(
                x=alt.X("anio:Q", title=None, axis=alt.Axis(format="d", tickMinStep=1),
                        scale=alt.Scale(zero=False, nice=False)), y=y)
            hover = base.mark_point(size=120, opacity=0).encode(tooltip=tooltip)
            show((base.mark_line(color=BLUE, strokeWidth=2) + hover).properties(height=170))


def heatmap(df: pd.DataFrame, names: list[str]) -> None:
    mid = float(df["n"].max() or 0) * 0.45
    base = alt.Chart(df).encode(
        x=alt.X("tema_b:N", sort=names, title=None,
                axis=alt.Axis(orient="top", labelAngle=-35, labelLimit=200, labelOverlap=False)),
        y=alt.Y("tema_a:N", sort=names, title=None, axis=alt.Axis(labelLimit=240, labelOverlap=False)))
    cells = base.mark_rect(stroke="white", strokeWidth=2).encode(
        color=alt.Color("n:Q", title="Registros", scale=alt.Scale(range=SEQUENTIAL)),
        tooltip=[alt.Tooltip("tema_a:N", title="Tema"), alt.Tooltip("tema_b:N", title="Cruzado con"),
                 alt.Tooltip("n:Q", format=",", title="En ambos"),
                 alt.Tooltip("pct_de_a:Q", format=".1f", title="% del primer tema")])
    text = base.mark_text(fontSize=11).encode(
        text=alt.Text("n:Q", format=","),
        color=alt.condition(alt.datum.n > mid, alt.value("white"), alt.value("#191919")))
    show((cells + text).properties(height=460))


def semantic_map(points: pd.DataFrame, groups: pd.DataFrame | None, highlight: int | None) -> None:
    """Mapa t-SNE. Con `groups=None` se dibujan solo los puntos, sin grupos; con grupos, cada
    uno de un color (o, si se resalta uno, ese en naranja y el resto en gris)."""
    if groups is None:
        color = alt.value(BLUE)
    elif highlight is None:
        color = alt.Color("grupo:N", title="Grupo", legend=alt.Legend(orient="top"),
                          scale=alt.Scale(scheme="tableau10" if len(groups) <= 10 else "tableau20"))
    else:
        color = alt.condition(alt.datum.grupo == highlight, alt.value(ORANGE), alt.value(MUTED))
    axis = dict(title=None, axis=None, scale=alt.Scale(zero=False))
    tooltip = [alt.Tooltip("titulo:N", title="Título"), alt.Tooltip("anio:Q", title="Año")]
    if groups is not None:
        tooltip.append(alt.Tooltip("grupo:Q", title="Grupo"))
    dots = alt.Chart(points).mark_circle(size=28, opacity=0.6).encode(
        x=alt.X("x:Q", **axis), y=alt.Y("y:Q", **axis), color=color, tooltip=tooltip)
    if groups is None:
        show(dots.properties(height=620).interactive())
        return
    centers = alt.Chart(groups).encode(x="x:Q", y="y:Q", tooltip=["grupo:Q", "temas:N", "registros:Q"])
    badge = centers.mark_circle(size=520, color="#191919", opacity=0.9)
    number = centers.mark_text(color="white", fontWeight="bold", fontSize=13).encode(text="grupo:Q")
    show((dots + badge + number).properties(height=620).interactive())


QUERY_PICK = "articulo"   # nombre de la selección que lee el dashboard


def _pick():
    # empty=False: sin selección, ningún punto lleva borde.
    return alt.selection_point(name=QUERY_PICK, fields=["id"], on="click", clear="dblclick",
                               empty=False)


HIT_TOOLTIP = [alt.Tooltip("puesto:Q", title="Puesto"), alt.Tooltip("titulo:N", title="Título"),
               alt.Tooltip("anio:Q", title="Año"),
               alt.Tooltip("similitud:Q", format=".3f", title="Similitud")]


GROUP_COLORS = [BLUE, "#2a9d8f", "#8e5bd0", "#d4a017"]   # un color por subtema (máx. 4)


def results_map(points: pd.DataFrame, groups: pd.DataFrame | None, query: dict, key: str):
    """Mapa de los resultados alrededor de la consulta (rombo).

    `points` trae id, x, y, titulo, anio, grupo, puesto, similitud. Con `groups` se colorea
    cada subtema y se marca su número; sin ellos, todos los puntos en azul.
    Devuelve el evento de selección (clic en un punto).
    """
    import numpy as np

    reach = float(np.hypot(points["x"] - query["x"], points["y"] - query["y"]).max() or 1) * 1.1
    axis = dict(title=None, axis=None)
    sx = alt.Scale(domain=[query["x"] - reach, query["x"] + reach], nice=False)
    sy = alt.Scale(domain=[query["y"] - reach, query["y"] + reach], nice=False)
    pick = _pick()
    color = (alt.Color("grupo:N", title="Subtema", legend=alt.Legend(orient="top"),
                       scale=alt.Scale(range=GROUP_COLORS)) if groups is not None
             else alt.value(BLUE))
    dots = alt.Chart(points).mark_circle(size=110, opacity=0.85, stroke="#191919").encode(
        x=alt.X("x:Q", scale=sx, **axis), y=alt.Y("y:Q", scale=sy, **axis), color=color,
        strokeWidth=alt.condition(pick, alt.value(2.5), alt.value(0)),
        tooltip=HIT_TOOLTIP,
    ).add_params(pick)
    # La capa con la selección debe ir primero: si no, Vega-Lite falla y no dibuja nada.
    chart = dots
    if groups is not None:
        centers = alt.Chart(groups).encode(x=alt.X("x:Q", scale=sx), y=alt.Y("y:Q", scale=sy),
                                           tooltip=["grupo:Q", "temas:N", "registros:Q"])
        chart += centers.mark_circle(size=380, color="#191919", opacity=0.55)
        chart += centers.mark_text(color="white", fontWeight="bold", fontSize=11).encode(text="grupo:Q")
    chart += alt.Chart(pd.DataFrame([query])).mark_point(
        shape="diamond", size=420, filled=True, color=ORANGE, stroke="#191919", strokeWidth=1.5,
    ).encode(x=alt.X("x:Q", scale=sx), y=alt.Y("y:Q", scale=sy),
             tooltip=[alt.Tooltip("consulta:N", title="Tu consulta")])
    return st.altair_chart(chart.properties(height=560), width="stretch", key=key,
                           on_select="rerun", selection_mode=[QUERY_PICK])
