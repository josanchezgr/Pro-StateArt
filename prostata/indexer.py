"""Servicio que genera los vectores de la búsqueda semántica.

Uso:
    python -m prostata.indexer               # en bucle: indexa lo pendiente y espera
    python -m prostata.indexer --once        # una sola pasada
    python -m prostata.indexer --once --limit 1000   # prueba rápida

Variables: INDEX_INTERVAL_MINUTES (10), INDEX_THREADS (0 = todos los núcleos).
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import threading
import time
from pathlib import Path

from . import semantic
from .config import get_db_path

log = logging.getLogger("prostata.indexer")
_stop = threading.Event()


def run_once(embedder, db_path: str, limit: int | None = None) -> int:
    conn = semantic.connect_indexer(db_path, semantic.embeddings_path(db_path))
    start = time.monotonic()

    def progress(done: int, total: int) -> None:
        rate = done / max(time.monotonic() - start, 1e-6)
        log.info("%d/%d vectores · %.0f por segundo · faltan ~%.0f min",
                 done, total, rate, (total - done) / rate / 60)

    try:
        return semantic.index_pending(conn, embedder, limit=limit,
                                      should_stop=_stop.is_set, progress=progress)
    finally:
        conn.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--once", action="store_true", help="una sola pasada y termina")
    ap.add_argument("--limit", type=int, help="máximo de registros por pasada")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: _stop.set())
    wait = float(os.environ.get("INDEX_INTERVAL_MINUTES") or 10) * 60
    embedder = semantic.E5Embedder(threads=int(os.environ.get("INDEX_THREADS") or 0) or None)
    db_path = get_db_path()
    while not _stop.is_set():
        if Path(db_path).exists():
            try:
                done = run_once(embedder, db_path, args.limit)
                if done:
                    log.info("Pasada terminada: %d vectores nuevos", done)
            except Exception:
                if args.once:
                    raise
                log.exception("La indexación falló; se reintenta más tarde")
        else:
            log.info("Todavía no existe la base de datos (%s)", db_path)
        if args.once:
            break
        _stop.wait(wait)
    log.info("Indexador detenido")


if __name__ == "__main__":
    main()
