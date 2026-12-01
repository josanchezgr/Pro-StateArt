"""PubMed vía E-utilities (esearch + efetch XML)."""
from __future__ import annotations

import calendar
import re
import xml.etree.ElementTree as ET
from datetime import date
from typing import Iterator

from .. import equations
from .base import Collector, Item, dedupe_keywords
from .ncbi import EUTILS, base_params, iter_id_windows, make_http

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
BATCH = 200


def build_term(global_cfg: dict) -> str:
    return equations.pubmed(global_cfg)


def _txt(el) -> str:
    return "".join(el.itertext()).strip() if el is not None else ""


def _month(s: str | None) -> int:
    if not s:
        return 1
    s = s.strip()
    if s.isdigit():
        return min(max(int(s), 1), 12)
    return _MONTHS.get(s[:3].lower(), 1)


def _iso(y, m=None, d=None) -> str | None:
    if not y or not str(y).isdigit():
        return None
    mm = _month(m)
    day = int(d) if d and str(d).isdigit() else 1
    day = min(max(day, 1), calendar.monthrange(int(y), mm)[1])
    return f"{int(y):04d}-{mm:02d}-{day:02d}"


def _pub_date(article: ET.Element) -> str | None:
    # 1) fecha electrónica (más precisa); 2) fecha de la revista
    ad = article.find("Article/ArticleDate")
    if ad is not None:
        d = _iso(_txt(ad.find("Year")), _txt(ad.find("Month")), _txt(ad.find("Day")))
        if d:
            return d
    pd = article.find("Article/Journal/JournalIssue/PubDate")
    if pd is None:
        return None
    y = _txt(pd.find("Year"))
    if y:
        return _iso(y, _txt(pd.find("Month")), _txt(pd.find("Day")))
    medline = _txt(pd.find("MedlineDate"))  # p. ej. "2019 Jan-Feb"
    m = re.search(r"(\d{4})", medline)
    if not m:
        return None
    mm = re.search(r"\b([A-Za-z]{3})", medline[m.end():])
    return _iso(m.group(1), mm.group(1) if mm else None)


def parse_pubmed_xml(xml_bytes: bytes | str) -> list[Item]:
    root = ET.fromstring(xml_bytes)
    items: list[Item] = []
    for pa in root.iter("PubmedArticle"):
        mc = pa.find("MedlineCitation")
        if mc is None:
            continue
        pmid = _txt(mc.find("PMID"))
        title = _txt(mc.find("Article/ArticleTitle"))
        if not pmid or not title:
            continue
        abs_parts = []
        for at in mc.findall("Article/Abstract/AbstractText"):
            label, text = at.get("Label"), _txt(at)
            if text:
                abs_parts.append(f"{label}: {text}" if label else text)
        authors = []
        for a in mc.findall("Article/AuthorList/Author"):
            coll = _txt(a.find("CollectiveName"))
            if coll:
                authors.append(coll)
                continue
            last, ini = _txt(a.find("LastName")), _txt(a.find("Initials"))
            if last:
                authors.append(f"{last} {ini}".strip())
        if len(authors) > 20:
            authors = authors[:20] + ["et al."]
        kws = [_txt(m) for m in mc.findall("MeshHeadingList/MeshHeading/DescriptorName")]
        kws += [_txt(k) for k in mc.findall("KeywordList/Keyword")]
        doi = None
        for aid in pa.findall("PubmedData/ArticleIdList/ArticleId"):
            if aid.get("IdType") == "doi":
                doi = _txt(aid).lower()
        items.append(Item(
            uid=f"pmid:{pmid}", source="pubmed", kind="article", title=title,
            abstract="\n".join(abs_parts), authors="; ".join(authors),
            journal=_txt(mc.find("Article/Journal/Title")),
            published=_pub_date(mc), url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            doi=doi, keywords=dedupe_keywords(kws),
            extra={"pmid": pmid, "pub_types": [_txt(p) for p in mc.findall(
                "Article/PublicationTypeList/PublicationType")]},
        ))
    return items


class PubMedCollector(Collector):
    name = "pubmed"
    kind = "article"

    def __init__(self, cfg, global_cfg, http=None, store=None):
        super().__init__(cfg, global_cfg, http or make_http(), store)

    def collect(self, since: date, until: date) -> Iterator[Item]:
        term = build_term(self.global_cfg)
        # edat = fecha en que el registro entró a PubMed: así captamos también lo "tardío".
        for ids in iter_id_windows(self.http, "pubmed", term, "edat", since, until):
            for i in range(0, len(ids), BATCH):
                data = {**base_params(), "db": "pubmed", "retmode": "xml",
                        "rettype": "abstract", "id": ",".join(ids[i:i + BATCH])}
                xml = self.http.post_bytes(f"{EUTILS}/efetch.fcgi", data=data)
                yield from parse_pubmed_xml(xml)
