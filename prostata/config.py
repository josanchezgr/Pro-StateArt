"""Carga de configuración (config.yaml + variables de entorno)."""
from __future__ import annotations

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def get_db_path() -> str:
    return os.environ.get("DB_PATH", str(ROOT / "data" / "prostata.db"))


def load_config(path: str | None = None) -> dict:
    p = Path(path or os.environ.get("CONFIG_PATH", ROOT / "config.yaml"))
    with open(p, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}
    # Ecuación de búsqueda: acepta `search.concepts` (nuevo) o `search_terms` (formato anterior).
    search = cfg.get("search") or {}
    cfg["concepts"] = search.get("concepts") or [cfg.get("search_terms") or ["prostate"]]
    cfg["exclude_terms"] = search.get("exclude") or []
    cfg["search_terms"] = cfg["concepts"][0]
    cfg.setdefault("mesh_terms", [])
    cfg.setdefault("backfill_since", "2015-01-01")
    cfg.setdefault("overlap_days", 3)
    cfg.setdefault("sources", {})
    cfg.setdefault("topics", {})
    cfg.setdefault("keyword_stoplist", [])
    return cfg


def contact_email() -> str:
    return os.environ.get("CONTACT_EMAIL", "")


def ncbi_api_key() -> str:
    return os.environ.get("NCBI_API_KEY", "")
