"""Worker: ejecuta la ingesta al arrancar y luego cada INGEST_INTERVAL_HOURS (24 por defecto).

La primera vez (sin historial) hace la carga inicial; después, solo incrementales.
"""
from __future__ import annotations

import logging
import os
import signal
import threading
import time

from . import db, ingest
from .config import get_db_path

log = logging.getLogger("prostata.scheduler")
_stop = threading.Event()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: _stop.set())
    hours = float(os.environ.get("INGEST_INTERVAL_HOURS", "24"))
    on_start = os.environ.get("INGEST_ON_START", "true").lower() in ("1", "true", "yes")
    log.info("Worker activo. Intervalo: %.1f h. Ingesta al arrancar: %s", hours, on_start)
    conn = db.connect(get_db_path())
    stale = db.mark_stale_runs(conn)   # ejecuciones que quedaron "running" al reiniciar
    conn.close()
    if stale:
        log.info("%d ejecuciones colgadas marcadas como interrumpidas", stale)
    first = True
    while not _stop.is_set():
        if not first or on_start:
            try:
                ingest.run()
            except Exception:
                log.exception("Ciclo de ingesta falló; se reintenta en el próximo intervalo")
        first = False
        _stop.wait(hours * 3600)
    log.info("Worker detenido")


if __name__ == "__main__":
    main()
