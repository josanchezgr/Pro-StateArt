"""Datos SINTÉTICOS para probar el dashboard sin internet.

    python -m prostata.seed_demo            # carga ~400 registros marcados como 'demo'
    python -m prostata.seed_demo --remove   # los borra

Usa una base aparte con:  DB_PATH=data/demo.db python -m prostata.seed_demo
"""
from __future__ import annotations

import argparse
import random
from datetime import date, timedelta

from . import db
from .collectors.base import Item
from .config import get_db_path

TOPICS = {
    "gleason": ["Gleason grading", "ISUP grade group", "whole slide imaging", "histopathology"],
    "ai": ["deep learning", "convolutional neural network", "foundation model", "machine learning"],
    "imaging": ["mpMRI", "PI-RADS", "PSMA PET", "radiomics"],
    "omics": ["RNA-seq", "TCGA", "DNA methylation", "single-cell", "expression profiling"],
    "treatment": ["androgen deprivation", "enzalutamide", "brachytherapy", "active surveillance"],
    "bph": ["benign prostatic hyperplasia", "LUTS", "prostatitis"],
    "crpc": ["castration-resistant", "mCRPC", "abiraterone"],
}


def make_items(n: int = 400, seed: int = 7) -> list[Item]:
    rnd = random.Random(seed)
    today = date.today()
    out = []
    for i in range(n):
        topic = rnd.choice(list(TOPICS))
        kws = rnd.sample(TOPICS[topic], 2) + ["Humans", "Male", "Prostatic Neoplasms"]
        is_ds = rnd.random() < 0.25
        src = rnd.choice(["geo", "zenodo", "cbioportal"]) if is_ds else rnd.choice(
            ["pubmed", "pubmed", "pubmed", "europepmc"])
        pub = today - timedelta(days=rnd.randint(0, 365 * 5))
        out.append(Item(
            uid=f"demo:{i}", source="demo", kind="dataset" if is_ds else "article",
            title=f"[DEMO] Study {i} on {kws[0]} in prostate cancer",
            abstract=f"Synthetic record about {kws[0]} and {kws[1]} in prostate cancer. "
                     f"Used only to test the dashboard (topic: {topic}).",
            authors="Doe J; Roe R", journal="Demo Journal" if not is_ds else src.upper(),
            published=pub.isoformat(), url="https://example.org/demo", keywords=kws,
            extra={"demo": True},
        ))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--remove", action="store_true")
    args = ap.parse_args()
    conn = db.connect(get_db_path())
    if args.remove:
        conn.execute("DELETE FROM items WHERE uid LIKE 'demo:%'")
        conn.commit()
        print("Registros demo eliminados.")
    else:
        n = db.upsert_items(conn, make_items())
        print(f"{n} registros demo cargados en {get_db_path()}")


if __name__ == "__main__":
    main()
