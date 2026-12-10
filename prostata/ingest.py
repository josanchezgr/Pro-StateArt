"""Orquestador de ingesta.

Uso:
    python -m prostata.ingest                      # incremental (o carga inicial si no hay historial)
    python -m prostata.ingest --organ mama         # solo un órgano/tema (por defecto, todos)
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
from .config import DEFAULT_ORGAN, get_db_path, list_organs, load_config, normalize

log = logging.getLogger("prostata.ingest")
FLUSH = 500


def _key(kind: str, cfg: dict, source: str) -> str:
    """Clave de estado por órgano y fuente, p. ej. last_success:prostata:pubmed."""
    return f"{kind}:{cfg.get('organ', DEFAULT_ORGAN)}:{source}"


def _resolve_since(conn, source: str, cfg: dict, full: bool, since_arg: date | None) -> date:
    if since_arg:
        return since_arg
    backfill = date.fromisoformat(str(cfg["backfill_since"]))
    if full:
        return backfill
    last = db.get_state(conn, _key("last_success", cfg, source))
    if not last:
        return backfill
    return date.fromisoformat(last) - timedelta(days=int(cfg.get("overlap_days", 3)))


def _loaded_floor(conn, name: str, cfg: dict) -> date | None:
    """Fecha más antigua ya cubierta por la carga histórica de esta fuente para este órgano."""
    stored = db.get_state(conn, _key("floor", cfg, name))
    if stored:
        return date.fromisoformat(stored)
    # Bases creadas antes de existir este registro: se deduce de las ejecuciones previas.
    row = conn.execute(
        "SELECT MIN(since) m FROM ingest_runs WHERE source=? AND organ=? AND status='ok'",
        (name, cfg.get("organ", DEFAULT_ORGAN))).fetchone()
    return date.fromisoformat(row["m"]) if row and row["m"] else None


def ingest_source(conn, name: str, cfg: dict, since: date, until: date,
                  max_items: int | None = None, state: dict | None = None) -> tuple[int, int]:
    organ = cfg.get("organ", DEFAULT_ORGAN)
    tag = f"{organ}/{name}"
    collector = COLLECTORS[name](cfg["sources"].get(name, {}), cfg, store=db.StateStore(conn))
    run_id = db.start_run(conn, name, since, until, organ)
    log.info("[%s] %s → %s", tag, since, until)
    seen = new = 0
    buf: list = []
    try:
        for item in collector.collect(since, until):
            buf.append(item)
            seen += 1
            if len(buf) >= FLUSH:
                new += db.upsert_items(conn, buf, organ)
                buf = []
                log.info("[%s] %d vistos, %d nuevos", tag, seen, new)
            if max_items and seen >= max_items:
                log.info("[%s] tope max_items=%d alcanzado", tag, max_items)
                break
        new += db.upsert_items(conn, buf, organ)
    except Exception as exc:  # una fuente caída no debe frenar a las demás
        log.exception("[%s] falló", tag)
        new += db.upsert_items(conn, buf, organ)  # conservar lo ya descargado
        db.finish_run(conn, run_id, "error", seen, new, f"{type(exc).__name__}: {exc}")
        return seen, new
    db.finish_run(conn, run_id, "ok", seen, new)
    for key, value in (state if state is not None
                       else {_key("last_success", cfg, name): until.isoformat()}).items():
        db.set_state(conn, key, value)
    log.info("[%s] listo: %d vistos, %d nuevos", tag, seen, new)
    return seen, new


# Fuentes que comparten el límite de peticiones de NCBI van en el mismo carril (en serie).
LANES = {"pubmed": "ncbi", "geo": "ncbi"}


def _run_source(conn, name: str, scfg: dict, cfg: dict, until: date, full: bool,
                since: date | None, max_items: int | None) -> tuple[int, int]:
    cap = max_items or scfg.get("max_items")
    floor_cfg = date.fromisoformat(str(cfg["backfill_since"]))
    last = db.get_state(conn, _key("last_success", cfg, name))
    seen = new = 0
    if last and not full and not since:
        # Si backfill_since ahora es más antiguo que lo ya cargado, se descarga solo el hueco.
        floor = _loaded_floor(conn, name, cfg)
        if floor and floor_cfg < floor:
            log.info("[%s/%s] completando histórico: %s → %s", cfg.get("organ"), name, floor_cfg, floor)
            s_, n_ = ingest_source(conn, name, cfg, floor_cfg, floor, cap,
                                   state={_key("floor", cfg, name): floor_cfg.isoformat()})
            seen, new = seen + s_, new + n_
    s = _resolve_since(conn, name, cfg, full, since)
    fresh = (full or not last) and not since   # carga histórica completa
    s_, n_ = ingest_source(
        conn, name, cfg, s, until, cap,
        state={_key("last_success", cfg, name): until.isoformat(), _key("floor", cfg, name): s.isoformat()}
        if fresh else None)
    return seen + s_, new + n_


def _run_lane(db_path: str, jobs: list[tuple[str, dict, str]], until: date, full: bool,
              since: date | None, max_items: int | None) -> dict:
    """Un carril: sus trabajos (órgano, fuente) en serie, con su propia conexión."""
    conn = db.connect(db_path)
    try:
        return {label: _run_source(conn, name, cfg["sources"].get(name, {}), cfg, until, full,
                                   since, max_items)
                for label, cfg, name in jobs}
    finally:
        conn.close()


def run(sources: list[str] | None = None, full: bool = False, since: date | None = None,
        max_items: int | None = None, cfg: dict | None = None, db_path: str | None = None,
        organs: list[str] | None = None) -> dict:
    """Ejecuta la ingesta de cada órgano/tema configurado (o de los pedidos en `organs`).

    Las fuentes van en paralelo (una lenta no bloquea a las demás); dentro de cada fuente, los
    órganos van uno tras otro. Con `cfg` se usa esa configuración ya armada (un solo órgano).
    El resultado usa como clave la fuente si hay un solo órgano y "órgano/fuente" si hay varios.
    """
    if cfg is not None:
        cfgs = [normalize(dict(cfg))]
    else:
        cfgs = [load_config(o) for o in (organs or list(list_organs()))]
    path = db_path or get_db_path()
    db.connect(path).close()   # crea el esquema (y migra) antes de lanzar los hilos
    lanes: dict[str, list] = {}
    for c in cfgs:
        for name, scfg in c["sources"].items():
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
            reason = COLLECTORS[name].skip_reason(c)
            if reason:
                log.info("[%s/%s] omitida: %s", c["organ"], name, reason)
                continue
            label = name if len(cfgs) == 1 else f"{c['organ']}/{name}"
            lanes.setdefault(LANES.get(name, name), []).append((label, c, name))
    summary: dict = {}
    if not lanes:
        return summary
    with ThreadPoolExecutor(max_workers=len(lanes)) as pool:
        futures = [pool.submit(_run_lane, path, jobs, date.today(), full, since, max_items)
                   for jobs in lanes.values()]
        for fut in futures:
            summary.update(fut.result())
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--source", nargs="*", choices=sorted(COLLECTORS))
    ap.add_argument("--organ", nargs="*", choices=list(list_organs()),
                    help="órganos/temas a cargar (por defecto, todos los de config.yaml)")
    ap.add_argument("--full", action="store_true", help="ignorar historial y cargar desde backfill_since")
    ap.add_argument("--since", type=date.fromisoformat, help="YYYY-MM-DD")
    ap.add_argument("--max-items", type=int)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    result = run(args.source, args.full, args.since, args.max_items, organs=args.organ)
    for name, (seen, new) in result.items():
        print(f"{name:24s} vistos={seen:7d} nuevos={new:7d}")


if __name__ == "__main__":
    main()
