"""Orquestador de ingesta.

Uso:
    python -m prostata.ingest                      # incremental (o carga inicial si no hay historial)
    python -m prostata.ingest --full               # re-hacer la carga inicial completa
    python -m prostata.ingest --source pubmed geo  # solo algunas fuentes
    python -m prostata.ingest --since 2000-01-01 --max-items 5000
"""
from __future__ import annotations

import argparse
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import db
from .collectors import COLLECTORS
from .config import get_db_path, load_config

log = logging.getLogger("prostata.ingest")
FLUSH = 500


def _resolve_since(conn, source: str, cfg: dict, full: bool, since_arg: date | None) -> date:
    if since_arg:
        return since_arg
    backfill = date.fromisoformat(str(cfg["backfill_since"]))
    if full:
        return backfill
    last = db.get_state(conn, f"last_success:{source}")
    if not last:
        return backfill
    return date.fromisoformat(last) - timedelta(days=int(cfg.get("overlap_days", 3)))


def _loaded_floor(conn, name: str) -> date | None:
    """Fecha más antigua ya cubierta por la carga histórica de esta fuente."""
    stored = db.get_state(conn, f"floor:{name}")
    if stored:
        return date.fromisoformat(stored)
    # Bases creadas antes de existir este registro: se deduce de las ejecuciones previas.
    row = conn.execute(
        "SELECT MIN(since) m FROM ingest_runs WHERE source=? AND status='ok'", (name,)).fetchone()
    return date.fromisoformat(row["m"]) if row and row["m"] else None


def ingest_source(conn, name: str, cfg: dict, since: date, until: date,
                  max_items: int | None = None, state: dict | None = None) -> tuple[int, int]:
    collector = COLLECTORS[name](cfg["sources"].get(name, {}), cfg, store=db.StateStore(conn))
    run_id = db.start_run(conn, name, since, until)
    log.info("[%s] %s → %s", name, since, until)
    seen = new = 0
    buf: list = []
    try:
        for item in collector.collect(since, until):
            buf.append(item)
            seen += 1
            if len(buf) >= FLUSH:
                new += db.upsert_items(conn, buf)
                buf = []
                log.info("[%s] %d vistos, %d nuevos", name, seen, new)
            if max_items and seen >= max_items:
                log.info("[%s] tope max_items=%d alcanzado", name, max_items)
                break
        new += db.upsert_items(conn, buf)
    except Exception as exc:  # una fuente caída no debe frenar a las demás
        log.exception("[%s] falló", name)
        new += db.upsert_items(conn, buf)  # conservar lo ya descargado
        db.finish_run(conn, run_id, "error", seen, new, f"{type(exc).__name__}: {exc}")
        return seen, new
    db.finish_run(conn, run_id, "ok", seen, new)
    for key, value in (state if state is not None
                       else {f"last_success:{name}": until.isoformat()}).items():
        db.set_state(conn, key, value)
    log.info("[%s] listo: %d vistos, %d nuevos", name, seen, new)
    return seen, new


# Fuentes que comparten el límite de peticiones de NCBI van en el mismo carril (en serie).
LANES = {"pubmed": "ncbi", "geo": "ncbi"}


def _run_source(conn, name: str, scfg: dict, cfg: dict, until: date, full: bool,
                since: date | None, max_items: int | None) -> tuple[int, int]:
    cap = max_items or scfg.get("max_items")
    floor_cfg = date.fromisoformat(str(cfg["backfill_since"]))
    last = db.get_state(conn, f"last_success:{name}")
    seen = new = 0
    if last and not full and not since:
        # Si backfill_since ahora es más antiguo que lo ya cargado, se descarga solo el hueco.
        floor = _loaded_floor(conn, name)
        if floor and floor_cfg < floor:
            log.info("[%s] completando histórico: %s → %s", name, floor_cfg, floor)
            s_, n_ = ingest_source(conn, name, cfg, floor_cfg, floor, cap,
                                   state={f"floor:{name}": floor_cfg.isoformat()})
            seen, new = seen + s_, new + n_
    s = _resolve_since(conn, name, cfg, full, since)
    fresh = (full or not last) and not since   # carga histórica completa
    s_, n_ = ingest_source(
        conn, name, cfg, s, until, cap,
        state={f"last_success:{name}": until.isoformat(), f"floor:{name}": s.isoformat()}
        if fresh else None)
    return seen + s_, new + n_


def _run_lane(db_path: str, names: list[str], cfg: dict, until: date, full: bool,
              since: date | None, max_items: int | None) -> dict:
    conn = db.connect(db_path)   # cada carril, su propia conexión
    try:
        return {n: _run_source(conn, n, cfg["sources"].get(n, {}), cfg, until, full, since, max_items)
                for n in names}
    finally:
        conn.close()


def run(sources: list[str] | None = None, full: bool = False, since: date | None = None,
        max_items: int | None = None, cfg: dict | None = None, db_path: str | None = None) -> dict:
    """Ejecuta las fuentes en paralelo (una fuente lenta no bloquea a las demás)."""
    cfg = cfg or load_config()
    path = db_path or get_db_path()
    db.connect(path).close()   # crea el esquema antes de lanzar los hilos
    lanes: dict[str, list[str]] = {}
    for name, scfg in cfg["sources"].items():
        if name not in COLLECTORS:
            log.warning("Fuente desconocida en config: %s", name)
            continue
        if sources and name not in sources:
            continue
        if not (scfg or {}).get("enabled", True):
            continue
        need = COLLECTORS[name].requires_env
        if need and not os.environ.get(need):
            log.info("[%s] omitida: falta la variable %s", name, need)
            continue
        lanes.setdefault(LANES.get(name, name), []).append(name)
    summary: dict = {}
    if not lanes:
        return summary
    with ThreadPoolExecutor(max_workers=len(lanes)) as pool:
        futures = [pool.submit(_run_lane, path, names, cfg, date.today(), full, since, max_items)
                   for names in lanes.values()]
        for fut in futures:
            summary.update(fut.result())
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--source", nargs="*", choices=sorted(COLLECTORS))
    ap.add_argument("--full", action="store_true", help="ignorar historial y cargar desde backfill_since")
    ap.add_argument("--since", type=date.fromisoformat, help="YYYY-MM-DD")
    ap.add_argument("--max-items", type=int)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    result = run(args.source, args.full, args.since, args.max_items)
    for name, (seen, new) in result.items():
        print(f"{name:12s} vistos={seen:7d} nuevos={new:7d}")


if __name__ == "__main__":
    main()
