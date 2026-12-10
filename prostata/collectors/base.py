"""Contrato común de los colectores."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import Iterator

from ..http import Http


@dataclass
class Item:
    uid: str                      # clave canónica única (sirve para deduplicar)
    source: str                   # pubmed | europepmc | geo | gdc | cbioportal | zenodo
    kind: str                     # 'article' | 'dataset'
    title: str
    abstract: str = ""
    authors: str = ""
    journal: str = ""
    published: str | None = None  # YYYY-MM-DD
    url: str = ""
    doi: str | None = None
    keywords: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)


def dedupe_keywords(words: list[str], cap: int = 40) -> list[str]:
    seen, out = set(), []
    for w in words:
        w = (w or "").strip()
        k = w.lower()
        if w and k not in seen:
            seen.add(k)
            out.append(w)
    return out[:cap]


class Collector(ABC):
    """Para añadir una fuente: subclase + registrarla en collectors/__init__.py."""

    name: str = ""
    kind: str = "article"
    min_interval: float = 0.0
    requires_env: str | None = None   # variable de entorno obligatoria (p. ej. una API key)

    def __init__(self, cfg: dict, global_cfg: dict, http: Http | None = None, store=None):
        self.cfg = cfg or {}
        self.global_cfg = global_cfg
        self.http = http or Http(min_interval=self.min_interval)
        self.store = store   # get/set de estado persistente (para retomar cargas largas)

    @classmethod
    def skip_reason(cls, global_cfg: dict) -> str | None:
        """Motivo para no correr con esta configuración de órgano (None = sí corre)."""
        return None

    @abstractmethod
    def collect(self, since: date, until: date) -> Iterator[Item]:
        """Genera Items publicados/agregados entre since y until (inclusive)."""
