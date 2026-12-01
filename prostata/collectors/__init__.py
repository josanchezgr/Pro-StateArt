from .cbioportal import CBioPortalCollector
from .europepmc import EuropePMCCollector
from .gdc import GDCCollector
from .geo import GEOCollector
from .imports import ImportsCollector
from .openalex import OpenAlexCollector
from .pubmed import PubMedCollector
from .scopus import ScopusCollector
from .zenodo import ZenodoCollector

# Para añadir una fuente nueva: crea su clase (ver base.Collector) y regístrala aquí.
COLLECTORS = {c.name: c for c in (
    PubMedCollector, EuropePMCCollector, OpenAlexCollector, ScopusCollector, ImportsCollector,
    GEOCollector, GDCCollector, CBioPortalCollector, ZenodoCollector,
)}
