"""GDC (NCI Genomic Data Commons): proyectos del órgano, p. ej. TCGA-PRAD para próstata.

El sitio primario se toma de `gdc_primary_site` en la config del órgano.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Iterator

from .base import Collector, Item, dedupe_keywords

URL = "https://api.gdc.cancer.gov/projects"
FIELDS = ",".join([
    "project_id", "name", "primary_site", "disease_type", "program.name",
    "summary.case_count", "summary.file_count",
    "summary.data_categories.data_category",
    "summary.experimental_strategies.experimental_strategy",
])


def parse_project(h: dict) -> Item | None:
    pid = h.get("project_id")
    if not pid:
        return None
    s = h.get("summary") or {}
    cats = [c.get("data_category", "") for c in s.get("data_categories", [])]
    strategies = [c.get("experimental_strategy", "") for c in s.get("experimental_strategies", [])]
    program = (h.get("program") or {}).get("name", "")
    diseases = ", ".join(h.get("disease_type") or [])
    abstract = (
        f"Proyecto {pid} del programa {program}. Enfermedad: {diseases}. "
        f"{s.get('case_count', '?')} casos, {s.get('file_count', '?')} archivos. "
        f"Categorías de datos: {', '.join(cats)}. Estrategias: {', '.join(strategies)}."
    )
    return Item(
        uid=f"gdc:{pid}", source="gdc", kind="dataset",
        title=f"{pid}: {h.get('name', '')}".strip(), abstract=abstract,
        journal=f"GDC / {program}".strip(" /"), published=None,
        url=f"https://portal.gdc.cancer.gov/projects/{pid}",
        keywords=dedupe_keywords(["GDC", program] + cats + strategies),
        extra={"project_id": pid, "cases": s.get("case_count"), "files": s.get("file_count")},
    )


class GDCCollector(Collector):
    name = "gdc"
    kind = "dataset"
    min_interval = 0.2

    @classmethod
    def skip_reason(cls, global_cfg: dict) -> str | None:
        return None if global_cfg.get("gdc_primary_site") else "el órgano no define gdc_primary_site"

    def collect(self, since: date, until: date) -> Iterator[Item]:
        # Catálogo pequeño: se consulta completo en cada ejecución (idempotente).
        sites = list(self.global_cfg.get("gdc_primary_site") or [])
        filters = {"op": "in", "content": {"field": "primary_site", "value": sites}}
        data = self.http.get_json(URL, params={
            "filters": json.dumps(filters), "fields": FIELDS, "size": 200, "format": "JSON"})
        for h in (data.get("data") or {}).get("hits", []):
            item = parse_project(h)
            if item:
                yield item
