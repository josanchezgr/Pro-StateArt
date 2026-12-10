"""Carga de configuración (config.yaml + variables de entorno).

El yaml tiene una parte común (fuentes, fechas, stoplist) y una sección `organs:` con lo propio
de cada órgano o tema (ecuación, MeSH, temas rápidos, filtros de GDC y cBioPortal).
`load_config(organ)` junta ambas y devuelve un dict con las mismas claves de siempre, así los
colectores no necesitan saber de órganos.
"""
from __future__ import annotations

import copy
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
# Órgano al que pertenecen los datos cargados antes de existir la sección `organs:`.
DEFAULT_ORGAN = "prostata"
# Claves que cada órgano puede definir (si no, se usa el valor común, cuando existe).
ORGAN_KEYS = ("name", "search", "search_terms", "mesh_terms", "topics",
              "gdc_primary_site", "cbioportal_match")


def get_db_path() -> str:
    return os.environ.get("DB_PATH", str(ROOT / "data" / "prostata.db"))


def _read_yaml(path: str | None = None) -> dict:
    p = Path(path or os.environ.get("CONFIG_PATH", ROOT / "config.yaml"))
    with open(p, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _organs(raw: dict) -> dict[str, dict]:
    """Sección `organs:`; si no existe, la parte común hace de único órgano (formato anterior)."""
    organs = raw.get("organs")
    if organs:
        return {str(k): (v or {}) for k, v in organs.items()}
    legacy = {"name": "Próstata", "gdc_primary_site": ["Prostate Gland"],
              "cbioportal_match": ["prostat", "prad"]}
    return {DEFAULT_ORGAN: {**legacy, **{k: raw[k] for k in ORGAN_KEYS if k in raw}}}


def list_organs(path: str | None = None) -> dict[str, str]:
    """{clave: nombre visible} en el orden del yaml."""
    return {k: v.get("name") or k.capitalize() for k, v in _organs(_read_yaml(path)).items()}


def _merge_sources(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base or {})
    for name, scfg in (override or {}).items():
        out[name] = {**(out.get(name) or {}), **(scfg or {})}
    return out


def load_config(organ: str | None = None, path: str | None = None) -> dict:
    raw = _read_yaml(path)
    organs = _organs(raw)
    key = organ or next(iter(organs))
    if key not in organs:
        raise KeyError(f"Órgano desconocido en config.yaml: {key} (hay: {', '.join(organs)})")
    spec = organs[key]
    cfg = {k: v for k, v in raw.items() if k not in ORGAN_KEYS and k != "organs"}
    cfg.update({k: v for k, v in spec.items() if k != "sources"})
    cfg["sources"] = _merge_sources(raw.get("sources"), spec.get("sources"))
    cfg["organ"] = key
    cfg["organ_name"] = spec.get("name") or key.capitalize()
    return normalize(cfg)


def normalize(cfg: dict) -> dict:
    """Completa valores por defecto y traduce la ecuación al formato interno."""
    # Ecuación de búsqueda: acepta `search.concepts` (nuevo) o `search_terms` (formato anterior).
    search = cfg.get("search") or {}
    cfg["concepts"] = search.get("concepts") or [cfg.get("search_terms") or ["prostate"]]
    cfg["exclude_terms"] = search.get("exclude") or []
    cfg["search_terms"] = cfg["concepts"][0]
    cfg.setdefault("organ", DEFAULT_ORGAN)
    cfg.setdefault("organ_name", cfg["organ"].capitalize())
    cfg.setdefault("mesh_terms", [])
    cfg.setdefault("backfill_since", "2015-01-01")
    cfg.setdefault("overlap_days", 3)
    cfg.setdefault("sources", {})
    cfg.setdefault("topics", {})
    cfg.setdefault("keyword_stoplist", [])
    cfg.setdefault("gdc_primary_site", [])
    cfg.setdefault("cbioportal_match", [])
    return cfg


def contact_email() -> str:
    return os.environ.get("CONTACT_EMAIL", "")


def ncbi_api_key() -> str:
    return os.environ.get("NCBI_API_KEY", "")
