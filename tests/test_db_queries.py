from datetime import date, timedelta

import pytest

from prostata import db, ingest, queries as q
from prostata.collectors.base import Collector, Item
from prostata.queries import Filters


def mk(uid, title, abstract="", kws=(), source="pubmed", kind="article", published="2024-05-01"):
    return Item(uid=uid, source=source, kind=kind, title=title, abstract=abstract,
                keywords=list(kws), published=published, url="https://x/" + uid)


@pytest.fixture
def conn(tmp_path):
    c = db.connect(str(tmp_path / "t.db"))
    db.upsert_items(c, [
        mk("pmid:1", "Deep learning for Gleason grading", "CNN on whole slide images", ["Humans"]),
        mk("pmid:2", "PSA screening trial", "Prostate-specific antigen outcomes", ["Male"]),
        mk("geo:GSE1", "Prostate RNA-seq", "expression", source="geo", kind="dataset", published=None),
        mk("pmid:3", "Capsaicin in rats", "capsaicin and psalm contain the letters inside longer words"),
    ])
    yield c
    c.close()


def test_upsert_dedup_and_merge(conn):
    n = db.upsert_items(conn, [Item(uid="pmid:1", source="europepmc", kind="article", title="x",
                                    abstract="", doi="10.1/z")])
    assert n == 0
    row = conn.execute("SELECT sources, doi FROM items WHERE uid='pmid:1'").fetchone()
    assert row["sources"] == "pubmed,europepmc" and row["doi"] == "10.1/z"
    assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 4


def test_abstract_filled_later_updates_search(conn):
    db.upsert_items(conn, [mk("pmid:9", "Sin resumen")])
    db.upsert_items(conn, [mk("pmid:9", "Sin resumen", abstract="radiomics inside", source="europepmc")])
    assert q.totals(conn, Filters(terms=("radiomics",)))["total"] == 1


def test_keyword_filters(conn):
    assert q.totals(conn, Filters(terms=("gleason",)))["total"] == 1
    assert q.totals(conn, Filters(terms=("gleason", "rna-seq")))["total"] == 2           # cualquiera
    assert q.totals(conn, Filters(terms=("gleason", "rna-seq"), match_all=True))["total"] == 0
    assert q.totals(conn, Filters(terms=("whole slide",)))["total"] == 1                  # multi-palabra
    assert q.totals(conn, Filters(terms=("PSA",)))["total"] == 1       # palabra corta: no casa "psalm"
    assert q.totals(conn, Filters(terms=("prostate",), exclude=("rna-seq",)))["total"] == 1
    assert q.totals(conn, Filters(topic_terms=("Gleason", "RNA-seq")))["total"] == 2
    assert q.totals(conn, Filters(terms=("próstata",)))["total"] == 0                     # tildes ok, sin error


def test_kind_source_date_filters(conn):
    assert q.totals(conn, Filters(kinds=("dataset",)))["total"] == 1
    assert q.totals(conn, Filters(sources=("geo",)))["total"] == 1
    # el dataset sin fecha usa su fecha de ingesta (hoy)
    today = date.today().isoformat()
    assert q.totals(conn, Filters(date_from=today))["total"] == 1
    assert q.totals(conn, Filters(date_to="2024-12-31"))["total"] == 3
    assert q.totals(conn, Filters(added_days=7))["total"] == 4


def test_aggregates(conn):
    f = Filters()
    assert q.monthly(conn, f)["n"].sum() == 4
    assert set(q.by_source(conn, f)["fuente"]) == {"PubMed", "GEO"}
    kw = q.top_keywords(conn, f, stop={"humans"})
    assert "Humans" not in set(kw["palabra clave"]) and "Male" in set(kw["palabra clave"])
    assert len(q.list_items(conn, f)) == 4


class FlakyCollector(Collector):
    name = "pubmed"

    def __init__(self, *a, **k):
        pass

    def collect(self, since, until):
        yield mk("pmid:100", "uno")
        raise RuntimeError("API caída")


class GoodCollector(Collector):
    name = "geo"

    def __init__(self, *a, **k):
        pass

    def collect(self, since, until):
        yield mk("geo:GSE9", "otro", source="geo", kind="dataset")


def test_ingest_isolates_failures_and_tracks_state(tmp_path, monkeypatch):
    monkeypatch.setitem(ingest.COLLECTORS, "pubmed", FlakyCollector)
    monkeypatch.setitem(ingest.COLLECTORS, "geo", GoodCollector)
    cfg = {"backfill_since": "2020-01-01", "overlap_days": 3,
           "sources": {"pubmed": {}, "geo": {}}}
    path = str(tmp_path / "i.db")
    res = ingest.run(cfg=cfg, db_path=path)
    assert res["pubmed"] == (1, 1) and res["geo"] == (1, 1)     # lo descargado antes del fallo se conserva
    c = db.connect(path)
    runs = {r["source"]: r["status"] for r in c.execute("SELECT source, status FROM ingest_runs")}
    assert runs == {"pubmed": "error", "geo": "ok"}
    assert db.get_state(c, "last_success:geo") == date.today().isoformat()
    assert db.get_state(c, "last_success:pubmed") is None        # no avanza si falló
    # 2.ª ejecución: geo ya es incremental (desde hoy - overlap), pubmed repite la carga inicial
    assert ingest._resolve_since(c, "geo", cfg, False, None) == date.today() - timedelta(days=3)
    assert ingest._resolve_since(c, "pubmed", cfg, False, None) == date(2020, 1, 1)
    c.close()


def test_backfill_gap_is_filled_when_config_goes_further_back(tmp_path, monkeypatch):
    calls = []

    class Rec(Collector):
        name = "pubmed"

        def __init__(self, *a, **k):
            pass

        def collect(self, since, until):
            calls.append((since, until))
            return iter([])

    monkeypatch.setitem(ingest.COLLECTORS, "pubmed", Rec)
    path = str(tmp_path / "g.db")
    cfg = {"backfill_since": "2015-01-01", "overlap_days": 3, "sources": {"pubmed": {}}}
    ingest.run(cfg=cfg, db_path=path)                         # carga inicial desde 2015
    assert calls[-1][0] == date(2015, 1, 1) and len(calls) == 1
    ingest.run(cfg=cfg, db_path=path)                         # incremental normal
    assert len(calls) == 2 and calls[-1][0] > date(2020, 1, 1)
    cfg["backfill_since"] = "1900-01-01"
    ingest.run(cfg=cfg, db_path=path)                         # hueco 1900 → 2015 + incremental
    assert calls[2] == (date(1900, 1, 1), date(2015, 1, 1)) and len(calls) == 4
    ingest.run(cfg=cfg, db_path=path)                         # ya no hay hueco
    assert len(calls) == 5


def test_legacy_db_without_floor_state_infers_it_from_runs(tmp_path, monkeypatch):
    calls = []

    class Rec(Collector):
        name = "pubmed"

        def __init__(self, *a, **k):
            pass

        def collect(self, since, until):
            calls.append((since, until))
            return iter([])

    monkeypatch.setitem(ingest.COLLECTORS, "pubmed", Rec)
    path = str(tmp_path / "l.db")
    c = db.connect(path)                                      # simula una base de la versión anterior
    rid = db.start_run(c, "pubmed", date(2015, 1, 1), date.today())
    db.finish_run(c, rid, "ok", 0, 0)
    db.set_state(c, "last_success:pubmed", date.today().isoformat())
    c.close()
    cfg = {"backfill_since": "1900-01-01", "overlap_days": 3, "sources": {"pubmed": {}}}
    ingest.run(cfg=cfg, db_path=path)
    assert calls[0] == (date(1900, 1, 1), date(2015, 1, 1))
