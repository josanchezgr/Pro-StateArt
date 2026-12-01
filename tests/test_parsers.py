"""Parsers de cada fuente contra respuestas de ejemplo con el formato real de cada API."""
from datetime import date

from prostata.collectors import cbioportal, europepmc, gdc, geo, pubmed, zenodo
from prostata.collectors.ncbi import iter_id_windows

PUBMED_XML = b"""<?xml version="1.0"?>
<!DOCTYPE PubmedArticleSet PUBLIC "-//NLM//DTD PubMedArticle, 1st January 2024//EN" "x.dtd">
<PubmedArticleSet>
 <PubmedArticle>
  <MedlineCitation>
   <PMID Version="1">111</PMID>
   <Article>
    <Journal><JournalIssue><PubDate><Year>2024</Year><Month>Mar</Month></PubDate></JournalIssue>
      <Title>Eur Urol</Title></Journal>
    <ArticleTitle>Deep learning for <i>Gleason</i> grading.</ArticleTitle>
    <Abstract>
      <AbstractText Label="BACKGROUND">Grading is hard.</AbstractText>
      <AbstractText Label="RESULTS">The model works.</AbstractText>
    </Abstract>
    <AuthorList>
      <Author><LastName>Perez</LastName><Initials>J</Initials></Author>
      <Author><CollectiveName>PROMIS Group</CollectiveName></Author>
    </AuthorList>
    <ArticleDate DateType="Electronic"><Year>2024</Year><Month>02</Month><Day>29</Day></ArticleDate>
    <PublicationTypeList><PublicationType>Journal Article</PublicationType></PublicationTypeList>
   </Article>
   <MeshHeadingList>
     <MeshHeading><DescriptorName>Prostatic Neoplasms</DescriptorName></MeshHeading>
     <MeshHeading><DescriptorName>Humans</DescriptorName></MeshHeading>
   </MeshHeadingList>
   <KeywordList><Keyword>deep learning</Keyword><Keyword>humans</Keyword></KeywordList>
  </MedlineCitation>
  <PubmedData><ArticleIdList>
    <ArticleId IdType="pubmed">111</ArticleId><ArticleId IdType="doi">10.1000/ABC</ArticleId>
  </ArticleIdList></PubmedData>
 </PubmedArticle>
 <PubmedArticle>
  <MedlineCitation>
   <PMID>222</PMID>
   <Article>
    <Journal><JournalIssue><PubDate><MedlineDate>2019 Jan-Feb</MedlineDate></PubDate></JournalIssue>
      <Title>J Urol</Title></Journal>
    <ArticleTitle>No abstract paper</ArticleTitle>
   </Article>
  </MedlineCitation>
 </PubmedArticle>
</PubmedArticleSet>"""


def test_pubmed_parse():
    items = pubmed.parse_pubmed_xml(PUBMED_XML)
    assert [i.uid for i in items] == ["pmid:111", "pmid:222"]
    a = items[0]
    assert a.title == "Deep learning for Gleason grading."
    assert a.abstract == "BACKGROUND: Grading is hard.\nRESULTS: The model works."
    assert a.authors == "Perez J; PROMIS Group"
    assert a.published == "2024-02-29"            # prefiere la fecha electrónica
    assert a.doi == "10.1000/abc"
    assert a.keywords == ["Prostatic Neoplasms", "Humans", "deep learning"]  # sin duplicados
    assert items[1].published == "2019-01-01" and items[1].abstract == ""


def test_pubmed_term():
    t = pubmed.build_term({"search_terms": ["prostate"], "mesh_terms": ["Prostate"]})
    assert t == '("prostate"[tiab] OR "Prostate"[MeSH Terms])'


def test_europepmc_parse_and_query():
    r = {"id": "PPR999", "source": "PPR", "doi": "10.1101/X", "title": "A <b>preprint</b>",
         "abstractText": "<p>Text</p>", "authorString": "Doe J.", "firstPublicationDate": "2025-05-01",
         "bookOrReportDetails": {"publisher": "bioRxiv"}, "keywordList": {"keyword": ["psma"]}}
    it = europepmc.parse_result(r)
    assert it.uid == "doi:10.1101/x" and it.title == "A preprint" and it.abstract == "Text"
    assert it.journal == "bioRxiv" and it.extra["is_preprint"] is True
    assert europepmc.parse_result({**r, "pmid": "5"}).uid == "pmid:5"   # misma clave que PubMed
    qy = europepmc.build_query({"exclude_medline": True}, {"search_terms": ["prostate"]},
                               date(2025, 1, 1), date(2025, 2, 1))
    assert "TITLE:\"prostate\"" in qy and "FIRST_PDATE:[2025-01-01 TO 2025-02-01]" in qy
    assert qy.endswith("NOT SRC:MED")


def test_geo_parse():
    data = {"result": {"uids": ["200001", "300002"],
        "200001": {"accession": "GSE1", "title": "Prostate tumors", "summary": "S",
                   "gdstype": "Expression profiling by array;Genome binding", "taxon": "Homo sapiens",
                   "pdat": "2021/03/05", "n_samples": 40, "gpl": "570", "pubmedids": ["1"]},
        "300002": {"accession": "GSM5", "title": "ignored sample"}}}
    items = geo.parse_esummary(data)
    assert len(items) == 1
    g = items[0]
    assert g.uid == "geo:GSE1" and g.published == "2021-03-05" and g.kind == "dataset"
    assert "Homo sapiens" in g.keywords and g.url.endswith("acc=GSE1")


def test_gdc_parse():
    h = {"project_id": "TCGA-PRAD", "name": "Prostate Adenocarcinoma", "primary_site": ["Prostate Gland"],
         "disease_type": ["Adenomas and Adenocarcinomas"], "program": {"name": "TCGA"},
         "summary": {"case_count": 500, "file_count": 20000,
                     "data_categories": [{"data_category": "Transcriptome Profiling"}],
                     "experimental_strategies": [{"experimental_strategy": "RNA-Seq"}]}}
    it = gdc.parse_project(h)
    assert it.uid == "gdc:TCGA-PRAD" and "500 casos" in it.abstract and "RNA-Seq" in it.keywords
    assert it.published is None


def test_cbioportal_parse():
    s = {"studyId": "prad_tcga", "name": "Prostate Adenocarcinoma (TCGA)", "description": "<p>x</p>",
         "cancerTypeId": "prad", "importDate": "2023-03-14 12:00:00", "allSampleCount": 500,
         "cancerType": {"name": "Prostate Adenocarcinoma"}}
    it = cbioportal.parse_study(s)
    assert it.uid == "cbioportal:prad_tcga" and it.published == "2023-03-14"
    assert cbioportal.parse_study({"studyId": "brca", "name": "Breast", "cancerTypeId": "brca"}) is None


def test_zenodo_parse():
    h = {"id": 42, "doi": "10.5281/zenodo.42", "links": {"html": "https://zenodo.org/records/42"},
         "metadata": {"title": "Prostate MRI dataset", "description": "<p>desc</p>",
                      "publication_date": "2024-06-01", "creators": [{"name": "Doe, J"}],
                      "keywords": ["MRI", "mri"]}}
    it = zenodo.parse_record(h)
    assert it.uid == "zenodo:42" and it.abstract == "desc" and it.keywords == ["MRI"]


class FakeHttp:
    """esearch simulado: devuelve count real pero como máximo `limit` ids."""
    def __init__(self, per_day):
        self.per_day = per_day   # nº de registros por día
        self.calls = 0

    def get_json(self, url, params=None, headers=None):
        self.calls += 1
        a = date.fromisoformat(params["mindate"].replace("/", "-"))
        b = date.fromisoformat(params["maxdate"].replace("/", "-"))
        n = ((b - a).days + 1) * self.per_day
        ids = [f"{a.isoformat()}#{i}" for i in range(min(n, params["retmax"]))]
        return {"esearchresult": {"count": str(n), "idlist": ids}}


def test_id_windows_bisect_covers_everything():
    http = FakeHttp(per_day=10)
    # 30 días × 10 = 300 registros; límite 100 → hay que partir el rango
    windows = list(iter_id_windows(http, "pubmed", "x", "edat", date(2024, 1, 1), date(2024, 1, 30), limit=100))
    total = sum(len(w) for w in windows)
    assert total == 300 and len(windows) >= 3
    assert windows[0][0] > windows[-1][0]      # lo más reciente primero


def test_pubmed_collect_end_to_end_with_fake_http():
    class H(FakeHttp):
        def get_json(self, url, params=None, headers=None):
            self.calls += 1
            return {"esearchresult": {"count": "2", "idlist": ["111", "222"]}}

        def post_bytes(self, url, data=None):
            assert data["id"] == "111,222" and data["db"] == "pubmed"
            return PUBMED_XML

    c = pubmed.PubMedCollector({}, {"search_terms": ["prostate"], "mesh_terms": []}, http=H(1))
    items = list(c.collect(date(2024, 1, 1), date(2024, 1, 2)))
    assert [i.uid for i in items] == ["pmid:111", "pmid:222"]


def test_europepmc_pagination_stops_when_cursor_repeats():
    pages = [
        {"resultList": {"result": [{"id": "1", "source": "PPR", "title": "a"}]}, "nextCursorMark": "c2"},
        {"resultList": {"result": [{"id": "2", "source": "PPR", "title": "b"}]}, "nextCursorMark": "c2"},
    ]

    class H:
        def get_json(self, url, params=None, headers=None):
            return pages.pop(0)

    c = europepmc.EuropePMCCollector({}, {"search_terms": ["prostate"]}, http=H())
    assert [i.title for i in c.collect(date(2024, 1, 1), date(2024, 2, 1))] == ["a", "b"]
