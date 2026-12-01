import threading
import time
from datetime import date

import pytest
import requests

from prostata import db, ingest
from prostata.collectors import openalex, zenodo
from prostata.collectors.base import Collector, Item
from prostata.http import Http


def test_http_retries_connection_cut_midway(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    h = Http(net_retries=3)
    calls = {"n": 0}

    class R:
        content = b"ok"

        def raise_for_status(self):
            pass

    def fake(method, url, **kw):
        calls["n"] += 1
        if calls["n"] < 3:
            raise requests.exceptions.ChunkedEncodingError("Response ended prematurely")
        return R()

    monkeypatch.setattr(h.session, "request", fake)
    assert h.post_bytes("https://x") == b"ok" and calls["n"] == 3


def test_http_gives_up_after_retries(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    h = Http(net_retries=2)
    monkeypatch.setattr(h.session, "request",
                        lambda *a, **k: (_ for _ in ()).throw(requests.exceptions.ConnectionError("x")))
    with pytest.raises(requests.exceptions.ConnectionError):
        h.get_json("https://x")


def test_zenodo_page_size_is_allowed_for_anonymous():
    assert zenodo.PAGE <= 25


class Store(dict):
    def get(self, k):
        return dict.get(self, k)

    def set(self, k, v):
        self[k] = v


class FakeOA:
    """Devuelve una página con 1 trabajo por ventana; falla (429) en el año indicado."""
    def __init__(self, fail_year=None):
        self.fail_year, self.windows = fail_year, []

    def get_json(self, url, params=None, headers=None):
        flt = params["filter"]
        year = int(flt.split("from_publication_date:")[1][:4])
        self.windows.append(year)
        if year == self.fail_year:
            resp = requests.Response()
            resp.status_code = 429
            raise requests.HTTPError("429", response=resp)
        return {"results": [{"id": f"https://openalex.org/W{year}", "title": f"t{year}",
                             "publication_date": f"{year}-05-01",
                             "primary_location": {"landing_page_url": "https://www.mdpi.com/x",
                                                  "source": {"host_organization_name": "MDPI"}}}],
                "meta": {"next_cursor": None}}


def test_openalex_resumes_by_year_and_reports_budget():
    store, cfg = Store(), {"search_terms": ["prostate"]}
    http = FakeOA(fail_year=2022)
    c = openalex.OpenAlexCollector({}, cfg, http=http, store=store)
    got = []
    with pytest.raises(RuntimeError, match="presupuesto diario"):
        for it in c.collect(date(2020, 1, 1), date(2024, 6, 1)):
            got.append(it.title)
    assert got == ["t2024", "t2023"]                       # más reciente primero
    done = {k.rsplit(":", 1)[1] for k in store}
    assert done == {"2023"}                                # 2024 es parcial (no se marca); 2022 falló
    http2 = FakeOA()                                       # al día siguiente: no repite 2023
    c2 = openalex.OpenAlexCollector({}, cfg, http=http2, store=store)
    list(c2.collect(date(2020, 1, 1), date(2024, 6, 1)))
    assert 2023 not in http2.windows and http2.windows[0] == 2024 and 2022 in http2.windows


def test_sources_run_in_parallel_and_slow_one_does_not_block(tmp_path, monkeypatch):
    started = {}
    release = threading.Event()

    class Slow(Collector):
        name = "europepmc"

        def __init__(self, *a, **k):
            pass

        def collect(self, since, until):
            started["slow"] = True
            release.wait(5)
            return iter([])

    class Fast(Collector):
        name = "openalex"

        def __init__(self, *a, **k):
            pass

        def collect(self, since, until):
            yield Item(uid="doi:1", source="acm", kind="article", title="x")
            release.set()                 # solo termina la lenta cuando la rápida ya acabó

    monkeypatch.setitem(ingest.COLLECTORS, "europepmc", Slow)
    monkeypatch.setitem(ingest.COLLECTORS, "openalex", Fast)
    cfg = {"backfill_since": "2020-01-01", "overlap_days": 3,
           "sources": {"europepmc": {}, "openalex": {}}}
    t0 = time.time()
    res = ingest.run(cfg=cfg, db_path=str(tmp_path / "p.db"))
    assert res["openalex"] == (1, 1) and time.time() - t0 < 4   # en serie habría esperado 5 s


def test_stale_running_rows_are_closed(tmp_path):
    c = db.connect(str(tmp_path / "s.db"))
    db.start_run(c, "pubmed", date(2015, 1, 1), date(2026, 1, 1))
    assert db.mark_stale_runs(c) == 1
    row = c.execute("SELECT status, error FROM ingest_runs").fetchone()
    assert row["status"] == "error" and "reinició" in row["error"]
