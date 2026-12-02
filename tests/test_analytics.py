import numpy as np
import pytest

from prostata import analytics as a
from prostata import db, queries as q, semantic
from prostata.collectors.base import Item
from prostata.queries import Filters


def mk(uid, title, year, kws=(), kind="article", source="pubmed", authors="", journal="", extra=None):
    return Item(uid=uid, source=source, kind=kind, title=title, published=f"{year}-05-01",
                keywords=list(kws), authors=authors, journal=journal, extra=extra or {})


@pytest.fixture
def conn(tmp_path):
    c = db.connect(str(tmp_path / "a.db"))
    db.upsert_items(c, [
        mk("1", "MRI and deep learning", 2025, ["Radiomics", "Humans"], authors="Li J; Wang Y",
           journal="Prostate", extra={"pub_types": ["Journal Article", "Randomized Controlled Trial"]}),
        mk("2", "MRI study", 2025, ["radiomics"], authors="Jun Li", journal="PROSTATE",
           extra={"pub_types": ["Review"]}),
        mk("3", "Old surgery", 2021, ["Surgery"], authors="Li J, Smith A.", journal="Urology"),
        mk("4", "RNA dataset", 2024, kind="dataset", source="geo",
           extra={"gdstype": ["Expression profiling"], "taxon": "Homo sapiens; Mus musculus"}),
    ])
    yield c
    c.close()


TOPICS = {"Imagen": ["MRI"], "IA": ["deep learning"]}


def test_topics(conn):
    m = a.topic_matrix(conn, Filters(), TOPICS)
    t = a.topic_trends(m, list(TOPICS), 2026).set_index(["anio", "tema"])
    assert t.loc[(2025, "Imagen"), "pct"] == 100 and t.loc[(2025, "IA"), "pct"] == 50
    assert t.loc[(2021, "Imagen"), "n"] == 0
    co = a.topic_cooccurrence(m, list(TOPICS)).set_index(["tema_a", "tema_b"])
    assert co.loc[("Imagen", "IA"), "n"] == 1 and co.loc[("Imagen", "IA"), "pct_de_a"] == 50
    assert a.topic_matrix(conn, Filters(kinds=("dataset",)), TOPICS)["n"].sum() == 1


def test_keywords_merge_case_and_stoplist(conn):
    kw = q.top_keywords(conn, Filters(), stop={"humans"})
    assert dict(zip(kw["palabra clave"].str.lower(), kw["n"])) == {"radiomics": 2, "surgery": 1}
    assert q.keyword_key("Aged, 80 and over") == q.keyword_key("aged 80 and over")
    df, info = a.emerging_keywords(conn, Filters(), {"humans"}, 2026, min_count=1)
    assert info["reciente"] == (2024, 2026) and info["total_antes"] == 1
    assert [x.lower() for x in df["palabra clave"]] == ["radiomics"] and df["cambio"][0] == 100


def test_journals_authors_types_datasets(conn):
    assert list(a.top_journals(conn, Filters())["n"]) == [2, 1]
    assert a.split_authors("Wurschi GW, Corradini S.") == ["Wurschi G", "Corradini S"]
    assert a.split_authors("Ryan Phillips; Su Jin Lim; et al.") == ["Phillips R", "Lim S"]
    assert a.split_authors("Li J, et al.") == ["Li J"]
    assert a.top_authors(conn, Filters()).iloc[0].tolist() == ["Li J", 3]
    types, covered = a.publication_types(conn, Filters(), 2026)
    assert covered == 2
    assert set(types["tipo"]) == {"Ensayo clínico", "Ensayo aleatorizado", "Revisión"}
    d = a.dataset_summary(conn, Filters())
    assert set(d["organismo"]["organismo"]) == {"Homo sapiens", "Mus musculus"}
    assert d["repositorio"]["n"].sum() == 1
    empty = a.dataset_summary(conn, Filters(terms=("nada",)))
    assert empty["repositorio"].empty


def test_sample_and_semantic_map(tmp_path):
    pytest.importorskip("sklearn")
    c = db.connect(str(tmp_path / "m.db"))
    db.upsert_items(c, [mk(str(i), f"t{i}", 2025, ["A" if i < 30 else "B"]) for i in range(60)])
    ids = np.array([r[0] for r in c.execute("SELECT id FROM items ORDER BY id")])
    vecs = np.random.default_rng(1).normal(0, 0.05, (60, semantic.DIM)).astype(np.float32)
    vecs[:30, 0] += 1
    vecs[30:, 1] += 1
    index = semantic.VectorIndex(str(tmp_path / "none.db"))
    index.ids, index.vecs = ids, vecs
    assert len(index.sample(10)[0]) == 10 and len(index.sample(100, ids[:5])[0]) == 5
    points, groups = a.semantic_map(c, ids, vecs, set(), k=2)
    assert len(points) == 60 and sorted(groups["temas"]) == ["A", "B"]
