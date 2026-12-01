import numpy as np
import requests

from prostata import db, queries, semantic
from prostata.collectors.base import Item
from prostata.http import Http, redact


class FakeEmbedder:
    """Vector según la palabra presente; no descarga ningún modelo."""
    WORDS = ("mri", "genome", "surgery")

    def _vec(self, text):
        v = np.full(semantic.DIM, 1e-3, dtype=np.float32)
        for i, w in enumerate(self.WORDS):
            if w in text.lower():
                v[i] = 1
        return v / np.linalg.norm(v)

    def passages(self, texts):
        return np.stack([self._vec(t) for t in texts])

    def query(self, text):
        return self._vec(text)


def _item(n, title, abstract="", kind="article"):
    return Item(uid=f"doi:{n}", source="pubmed", kind=kind, title=title, abstract=abstract)


def test_index_search_filter_and_update(tmp_path):
    main = str(tmp_path / "p.db")
    emb = semantic.embeddings_path(main)
    c = db.connect(main)
    db.upsert_items(c, [_item(1, "MRI study"), _item(2, "Genome study"),
                        _item(3, "Surgery dataset", kind="dataset")])
    idx = semantic.VectorIndex(emb)
    assert idx.refresh() == 0                      # aún no existe el archivo

    w = semantic.connect_indexer(main, emb)
    fake = FakeEmbedder()
    assert semantic.index_pending(w, fake, batch=2, chunk=2) == 3
    assert semantic.index_pending(w, fake) == 0    # nada pendiente
    assert idx.refresh() == 3

    ids = {r["uid"]: r["id"] for r in c.execute("SELECT id, uid FROM items")}
    hits = idx.search(fake.query("genome"), top=2)
    assert hits[0][0] == ids["doi:2"] and len(hits) == 2

    allowed = queries.filtered_ids(c, queries.Filters(kinds=("dataset",)))
    assert [i for i, _ in idx.search(fake.query("genome"), allowed=np.array(allowed))] == [ids["doi:3"]]
    assert queries.filtered_ids(c, queries.Filters()) is None
    assert idx.search(fake.query("genome"), allowed=np.array([], dtype=np.int64)) == []

    # Llega el resumen que faltaba: se recalcula sin duplicar el registro en memoria.
    db.upsert_items(c, [_item(1, "MRI study", abstract="surgery outcomes")])
    assert semantic.index_pending(w, fake) == 1
    assert idx.refresh() == 3
    assert idx.search(fake.query("surgery mri"), top=1)[0][0] == ids["doi:1"]

    order = [ids["doi:3"], ids["doi:1"]]
    assert list(queries.items_by_ids(c, order)["id"]) == order

    c.execute("DELETE FROM items WHERE uid='doi:2'")
    c.commit()
    semantic.index_pending(w, fake)
    assert w.execute("SELECT COUNT(*) FROM emb.embeddings").fetchone()[0] == 2


def test_http_errors_hide_api_keys(monkeypatch):
    assert redact("x?a=1&api_key=SECRET&b=2") == "x?a=1&api_key=***&b=2"
    h = Http()

    def fake(method, url, **kw):
        r = requests.Response()
        r.status_code, r.url = 401, "https://x?api_key=SECRET"
        return r

    monkeypatch.setattr(h.session, "request", fake)
    try:
        h.get_json("https://x")
    except requests.HTTPError as exc:
        assert "SECRET" not in str(exc) and exc.response.status_code == 401
    else:
        raise AssertionError("debía fallar")
