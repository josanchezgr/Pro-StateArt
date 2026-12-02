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


def semantic_map(points: pd.DataFrame, groups: pd.DataFrame, highlight: int | None) -> None:
    color = (alt.value(BLUE) if highlight is None else
             alt.condition(alt.datum.grupo == highlight, alt.value(ORANGE), alt.value(MUTED)))
    axis = dict(title=None, axis=None, scale=alt.Scale(zero=False))
    dots = alt.Chart(points).mark_circle(size=28, opacity=0.6).encode(
        x=alt.X("x:Q", **axis), y=alt.Y("y:Q", **axis), color=color,
        tooltip=[alt.Tooltip("titulo:N", title="Título"), alt.Tooltip("anio:Q", title="Año"),
                 alt.Tooltip("grupo:Q", title="Grupo")])
    centers = alt.Chart(groups).encode(x="x:Q", y="y:Q", tooltip=["grupo:Q", "temas:N", "registros:Q"])
    badge = centers.mark_circle(size=520, color="#191919", opacity=0.9)
    number = centers.mark_text(color="white", fontWeight="bold", fontSize=13).encode(text="grupo:Q")
    show((dots + badge + number).properties(height=620).interactive())
