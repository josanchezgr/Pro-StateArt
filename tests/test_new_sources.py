from datetime import date

from prostata import db, equations, ingest
from prostata.collectors import imports, openalex, scopus
from prostata.collectors.base import Item

CFG1 = {"concepts": [["prostate", "prostatic"]], "mesh_terms": ["Prostate"]}
CFG2 = {"concepts": [["prostate"], ["deep learning", "machine learning"]],
        "exclude_terms": ["rat"], "mesh_terms": ["Prostate"]}


def test_equations_single_and_multi_block():
    assert equations.pubmed(CFG1) == '("prostate"[tiab] OR "prostatic"[tiab] OR "Prostate"[MeSH Terms])'
    assert equations.pubmed(CFG2) == (
        '("prostate"[tiab] OR "Prostate"[MeSH Terms]) AND ("deep learning"[tiab] OR '
        '"machine learning"[tiab]) NOT ("rat"[tiab])')
    assert equations.scopus(CFG2) == (
        'TITLE-ABS-KEY("prostate") AND TITLE-ABS-KEY("deep learning" OR "machine learning") '
        'AND NOT TITLE-ABS-KEY("rat")')
    assert equations.wos(CFG2).startswith('TS=("prostate") AND TS=(')
    assert equations.generic(CFG2) == '("prostate") AND ("deep learning" OR "machine learning") NOT ("rat")'
    # datasets: solo el primer bloque, sin el concepto de IA
    assert equations.geo(CFG2) == '("prostate"[All Fields]) AND gse[ETYP]'
    assert "deep learning" not in equations.zenodo(CFG2)


def test_equations_legacy_format_and_listing():
    legacy = {"search_terms": ["prostate"], "mesh_terms": []}
    assert equations.pubmed(legacy) == '("prostate"[tiab])'
    labels = [e["label"] for e in equations.all_equations(CFG1)]
    for needed in ("PubMed", "Scopus", "Web of Science", "ACM", "IEEE", "ScienceDirect", "SpringerNature",
                   "Nature", "Wiley", "Sage", "Taylor & Francis", "MDPI", "JMIR"):
        assert needed in labels


WORK = {
    "id": "https://openalex.org/W123", "doi": "https://doi.org/10.1109/ABC.1",
    "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/999"},
    "title": "Prostate segmentation with deep learning", "publication_date": "2025-04-02",
    "abstract_inverted_index": {"We": [0], "segment": [1], "prostate": [2, 4], "MRI": [3]},
    "authorships": [{"author": {"display_name": "Ana Perez"}}],
    "keywords": [{"display_name": "Segmentation"}],
    "primary_topic": {"display_name": "Medical imaging"},
    "primary_location": {"landing_page_url": "https://ieeexplore.ieee.org/document/1",
                         "source": {"display_name": "IEEE Access",
                                    "host_organization_name": "Institute of Electrical and Electronics Engineers"}},
    "locations": [{"landing_page_url": "https://www.mdpi.com/x", "source": {"host_organization_name": "MDPI AG"}}],
}


def test_openalex_classification_and_parse():
    assert openalex.abstract_from_index(WORK["abstract_inverted_index"]) == "We segment prostate MRI prostate"
    assert openalex.classify(WORK) == ["ieee", "mdpi"]
    items = openalex.parse_work(WORK, keep={"ieee", "mdpi", "wiley"})
    assert [i.source for i in items] == ["ieee", "mdpi"]
    assert {i.uid for i in items} == {"pmid:999"}            # misma clave que PubMed
    assert items[0].doi == "10.1109/abc.1" and items[0].published == "2025-04-02"
    # filtro por editoriales activas
    assert [i.source for i in openalex.parse_work(WORK, keep={"mdpi"})] == ["mdpi"]
    assert openalex.parse_work(WORK, keep={"wiley"}) == []
    assert openalex.parse_work(WORK, keep={"wiley"}, only_listed=False)[0].source == "openalex"


def test_nature_journals_are_not_counted_as_springer():
    w = {"id": "https://openalex.org/W9", "title": "t", "primary_location": {
        "landing_page_url": "https://www.nature.com/articles/x",
        "source": {"host_organization_name": "Springer Nature"}}}
    assert openalex.classify(w) == ["nature"]
    w["primary_location"]["landing_page_url"] = "https://link.springer.com/article/x"
    assert openalex.classify(w) == ["springer"]


def test_scopus_parse_and_query():
    e = {"dc:title": "PSA study", "dc:identifier": "SCOPUS_ID:777", "prism:doi": "10.1/X",
         "dc:creator": "Gomez J.", "prism:publicationName": "Urology", "prism:coverDate": "2024-02-01",
         "authkeywords": "psa | screening", "link": [{"@ref": "scopus", "@href": "https://scopus/r"}]}
    it = scopus.parse_entry(e)
    assert it.uid == "doi:10.1/x" and it.keywords == ["psa", "screening"] and it.url == "https://scopus/r"
    assert scopus.parse_entry({"error": "Result set was empty"}) is None
    assert scopus.build_query(CFG1, date(2015, 1, 1), date(2026, 1, 1)).endswith("PUBYEAR > 2014")
    assert scopus.build_query(CFG1, date(2026, 1, 1), date(2026, 1, 20)).endswith("ORIG-LOAD-DATE AFT 20260101")


RIS = """TY  - JOUR
TI  - Deep learning for Gleason grading
AU  - Perez, J
AU  - Gomez, L
PY  - 2023///
DA  - 2023/05/14/
JO  - J Pathol Inform
AB  - We grade prostate biopsies.
KW  - Gleason; deep learning
DO  - 10.1000/XYZ
UR  - https://example.org/a
ER  -

TY  - JOUR
T1  - Sin DOI ni fecha completa
PY  - 2021
ER  -
"""


def test_ris_parse():
    items = imports.parse_ris(RIS, "wos")
    assert len(items) == 2
    a, b = items
    assert a.uid == "doi:10.1000/xyz" and a.published == "2023-05-14" and a.source == "wos"
    assert a.authors == "Perez, J; Gomez, L" and a.keywords == ["Gleason", "deep learning"]
    assert b.uid.startswith("ris:wos:") and b.published == "2021-01-01"


def test_imports_collector_reads_subfolders(tmp_path, monkeypatch):
    (tmp_path / "ACM Digital").mkdir()
    (tmp_path / "ACM Digital" / "s1.ris").write_text(RIS, encoding="utf-8")
    (tmp_path / "LEEME.txt").write_text("ignorar")
    monkeypatch.setenv("IMPORTS_DIR", str(tmp_path))
    items = list(imports.ImportsCollector({}, {}).collect(date(2020, 1, 1), date(2026, 1, 1)))
    assert len(items) == 2 and {i.source for i in items} == {"acm_digital"}


def test_doi_merges_records_across_sources(tmp_path):
    c = db.connect(str(tmp_path / "m.db"))
    base = dict(kind="article", title="Same paper", published="2024-01-01")
    n1 = db.upsert_items(c, [Item(uid="pmid:5", source="pubmed", doi="10.1/same", **base)])
    n2 = db.upsert_items(c, [
        Item(uid="doi:10.1/same", source="ieee", doi="https://doi.org/10.1/SAME", abstract="abs", **base),
        Item(uid="doi:10.1/same", source="scopus", doi="10.1/same", **base)])
    assert (n1, n2) == (1, 0)
    rows = c.execute("SELECT uid, sources, abstract FROM items").fetchall()
    assert len(rows) == 1
    assert rows[0]["uid"] == "pmid:5" and rows[0]["sources"] == "pubmed,ieee,scopus" and rows[0]["abstract"] == "abs"


def test_source_without_key_is_skipped(tmp_path, monkeypatch):
    monkeypatch.delenv("SCOPUS_API_KEY", raising=False)
    cfg = {"backfill_since": "2020-01-01", "overlap_days": 3, "sources": {"scopus": {"enabled": True}}}
    assert ingest.run(cfg=cfg, db_path=str(tmp_path / "k.db")) == {}
