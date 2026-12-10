"""Ecuación de búsqueda central y su traducción a la sintaxis de cada base de datos.

Se define una sola vez en config.yaml (sección `search`):
  - concepts: lista de bloques; dentro de cada bloque los términos se unen con OR
              y los bloques entre sí con AND.
  - exclude:  términos que se excluyen (NOT).

Uso:  python -m prostata.equations [--organ citologia]   (imprime la ecuación para cada base)
"""
from __future__ import annotations


def _clean(t: str) -> str:
    return str(t).replace('"', "").replace(",", " ").strip()


def concepts(cfg: dict, datasets: bool = False) -> list[list[str]]:
    """Bloques de la ecuación. Para datasets solo se usa el primer bloque (el tema),
    porque exigir un segundo concepto (p. ej. 'deep learning') eliminaría casi todos."""
    blocks = cfg.get("concepts") or [cfg.get("search_terms") or []]
    blocks = [[_clean(t) for t in b if t and _clean(t)] for b in blocks]
    blocks = [b for b in blocks if b]
    return blocks[:1] if datasets else blocks


def exclusions(cfg: dict) -> list[str]:
    return [_clean(t) for t in cfg.get("exclude_terms", []) if t and _clean(t)]


def _compose(blocks, excl, fmt, wrap, not_kw="NOT", extras_first=()) -> str:
    parts = []
    for i, block in enumerate(blocks):
        terms = [fmt(t) for t in block] + (list(extras_first) if i == 0 else [])
        parts.append(wrap(" OR ".join(terms)))
    q = " AND ".join(parts)
    if excl:
        q += f" {not_kw} " + wrap(" OR ".join(fmt(t) for t in excl))
    return q


def _paren(s: str) -> str:
    return f"({s})"


def generic(cfg: dict, datasets: bool = False) -> str:
    return _compose(concepts(cfg, datasets), exclusions(cfg), lambda t: f'"{t}"', _paren)


def pubmed(cfg: dict) -> str:
    mesh = [f'"{m}"[MeSH Terms]' for m in cfg.get("mesh_terms", [])]
    return _compose(concepts(cfg), exclusions(cfg), lambda t: f'"{t}"[tiab]', _paren,
                    extras_first=mesh)


def europepmc(cfg: dict) -> str:
    return _compose(concepts(cfg), exclusions(cfg),
                    lambda t: f'TITLE:"{t}" OR ABSTRACT:"{t}"', _paren)


def geo(cfg: dict) -> str:
    q = _compose(concepts(cfg, True), [], lambda t: f'"{t}"[All Fields]', _paren)
    return f"{q} AND gse[ETYP]"


def zenodo(cfg: dict) -> str:
    return generic(cfg, datasets=True)


def openalex(cfg: dict) -> str:
    return generic(cfg)


def scopus(cfg: dict) -> str:
    return _compose(concepts(cfg), exclusions(cfg), lambda t: f'"{t}"',
                    lambda s: f"TITLE-ABS-KEY({s})", not_kw="AND NOT")


def wos(cfg: dict) -> str:
    return _compose(concepts(cfg), exclusions(cfg), lambda t: f'"{t}"',
                    lambda s: f"TS=({s})")


def _n_ops(eq: str) -> int:
    return eq.count(" OR ") + eq.count(" AND ") + eq.count(" NOT ")


def all_equations(cfg: dict) -> list[dict]:
    """Ecuación lista para pegar en cada base (las que no tienen API se usan a mano)."""
    gen = generic(cfg)
    manual = "Pégala en la búsqueda avanzada (título/resumen) y exporta en RIS a imports/{src}/."
    rows = [
        ("PubMed", pubmed(cfg), "Automático. Incluye etiquetas MeSH del config."),
        ("Europe PMC", europepmc(cfg), "Automático (preprints y registros fuera de MEDLINE)."),
        ("OpenAlex", openalex(cfg),
         "Automático. Trae todo y luego se quedan las editoriales activas en config.yaml."),
        ("Scopus", scopus(cfg), "Automático si defines SCOPUS_API_KEY; si no, úsala a mano."),
        ("Web of Science", wos(cfg), manual.format(src="wos")),
        ("ACM", gen, manual.format(src="acm")),
        ("IEEE", gen, manual.format(src="ieee")),
        ("ScienceDirect", gen, manual.format(src="sciencedirect")
         + " ScienceDirect admite como máximo 8 operadores booleanos por campo."),
        ("SpringerNature", gen, manual.format(src="springer")),
        ("Nature", gen, manual.format(src="nature")),
        ("Wiley", gen, manual.format(src="wiley")),
        ("Sage", gen, manual.format(src="sage")),
        ("Taylor & Francis", gen, manual.format(src="taylorfrancis")),
        ("MDPI", gen, manual.format(src="mdpi")),
        ("JMIR", gen, manual.format(src="jmir")),
        ("GEO (datasets)", geo(cfg), "Automático. Solo el primer bloque de la ecuación."),
        ("Zenodo (datasets)", zenodo(cfg), "Automático. Solo el primer bloque de la ecuación."),
    ]
    out = []
    for label, eq, note in rows:
        warn = ""
        if label == "ScienceDirect" and _n_ops(eq) > 8:
            warn = f" ⚠ Esta ecuación tiene {_n_ops(eq)} operadores: divídela en varias búsquedas."
        out.append({"label": label, "equation": eq, "note": note + warn})
    return out


if __name__ == "__main__":
    import argparse

    from .config import list_organs, load_config

    organs = list_organs()
    ap = argparse.ArgumentParser(description="Imprime la ecuación de cada base para un órgano/tema.")
    ap.add_argument("--organ", nargs="*", choices=list(organs), help="por defecto, todos")
    for organ in ap.parse_args().organ or organs:
        print(f"######## {organs[organ]} ({organ})\n")
        for e in all_equations(load_config(organ)):
            print(f"== {e['label']}\n{e['equation']}\n   {e['note']}\n")
