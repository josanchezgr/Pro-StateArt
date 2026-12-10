"""Capa de base de datos (SQLite). Escritura: worker. Lectura: dashboard.

Para pasar a PostgreSQL más adelante basta reemplazar este módulo y queries.py;
el resto (colectores, orquestador) no sabe nada de SQL.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .collectors.base import Item
from .config import DEFAULT_ORGAN
from .text import norm_doi, search_blob

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id          INTEGER PRIMARY KEY,
    uid         TEXT NOT NULL UNIQUE,   -- clave canónica: pmid:123 | doi:10.x | geo:GSE1 ...
    kind        TEXT NOT NULL,          -- 'article' | 'dataset'
    title       TEXT NOT NULL,
    abstract    TEXT,
    authors     TEXT,
    journal     TEXT,                   -- revista / repositorio / programa
    published   TEXT,                   -- YYYY-MM-DD (puede ser NULL en datasets sin fecha)
    url         TEXT,
    doi         TEXT,
    keywords    TEXT,                   -- separadas por '; '
    sources     TEXT NOT NULL,          -- fuentes que lo reportan, separadas por ','
    organs      TEXT NOT NULL DEFAULT 'prostata',  -- órganos/temas cuya búsqueda lo trajo, por ','
    extra       TEXT,                   -- JSON con campos específicos de cada fuente
    search_text TEXT NOT NULL,          -- texto normalizado para filtrar por palabras clave
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_doi ON items(doi);
CREATE INDEX IF NOT EXISTS idx_items_kind ON items(kind);
CREATE INDEX IF NOT EXISTS idx_items_published ON items(published);
CREATE INDEX IF NOT EXISTS idx_items_first_seen ON items(first_seen);

CREATE TABLE IF NOT EXISTS ingest_runs (
    id        INTEGER PRIMARY KEY,
    source    TEXT NOT NULL,
    organ     TEXT NOT NULL DEFAULT 'prostata',
    started   TEXT NOT NULL,
    finished  TEXT,
    since     TEXT,
    until     TEXT,
    n_seen    INTEGER DEFAULT 0,
    n_new     INTEGER DEFAULT 0,
    status    TEXT NOT NULL DEFAULT 'running',   -- running | ok | error
    error     TEXT
);

CREATE TABLE IF NOT EXISTS state (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def connect(path: str, readonly: bool = False) -> sqlite3.Connection:
    p = Path(path)
    if not readonly:
        p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=60)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous=NORMAL")
    if readonly:
        conn.execute("PRAGMA query_only=ON")
    else:
        conn.execute("PRAGMA journal_mode=WAL")  # lectores y escritor a la vez
        conn.executescript(SCHEMA)
        migrate(conn)
    return conn


def _columns(conn, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def needs_migration(conn) -> bool:
    return "organs" not in _columns(conn, "items")


def migrate(conn) -> None:
    """Pone al día una base creada con una versión anterior (idempotente).

    Antes había un solo órgano: todo lo cargado y el estado de cada fuente pasan a DEFAULT_ORGAN.
    ADD COLUMN con DEFAULT no reescribe la tabla, así que es instantáneo aun con millones de filas.
    """
    if "organs" not in _columns(conn, "items"):
        conn.execute(f"ALTER TABLE items ADD COLUMN organs TEXT NOT NULL DEFAULT '{DEFAULT_ORGAN}'")
    if "organ" not in _columns(conn, "ingest_runs"):
        conn.execute(f"ALTER TABLE ingest_runs ADD COLUMN organ TEXT NOT NULL DEFAULT '{DEFAULT_ORGAN}'")
    # last_success:pubmed → last_success:prostata:pubmed (igual con floor:)
    for (key,) in conn.execute(
            "SELECT key FROM state WHERE key LIKE 'last_success:%' OR key LIKE 'floor:%'").fetchall():
        prefix, rest = key.split(":", 1)
        if ":" not in rest:
            conn.execute("UPDATE OR IGNORE state SET key=? WHERE key=?",
                         (f"{prefix}:{DEFAULT_ORGAN}:{rest}", key))
    conn.commit()


def add_to_list(csv: str, value: str) -> str:
    """Agrega `value` a una lista separada por comas si no estaba."""
    parts = [x for x in (csv or "").split(",") if x]
    return ",".join(parts if value in parts else parts + [value])


def upsert_items(conn: sqlite3.Connection, items: list[Item], organ: str = DEFAULT_ORGAN) -> int:
    """Inserta o fusiona, marcando el órgano cuya búsqueda trajo cada registro.

    Devuelve cuántos eran nuevos en la base (un registro ya traído por otro órgano no cuenta
    como nuevo; solo se le agrega este órgano).
    """
    new = 0
    now = now_iso()
    cur = conn.cursor()
    for it in items:
        doi = norm_doi(it.doi)
        kw = "; ".join(it.keywords)
        blob = search_blob(it.title, it.abstract, kw, it.journal)
        # ¿Ya existe? Misma clave, o mismo DOI llegado desde otra fuente
        # (p. ej. PubMed + OpenAlex + Scopus): se fusiona en un solo registro.
        row = cur.execute(
            "SELECT uid, sources, organs, abstract FROM items WHERE uid=?", (it.uid,)).fetchone()
        if row is None and doi:
            row = cur.execute(
                "SELECT uid, sources, organs, abstract FROM items WHERE doi=?", (doi,)).fetchone()
        if row is None:
            cur.execute(
                """INSERT INTO items(uid,kind,title,abstract,authors,journal,published,url,doi,
                                     keywords,sources,organs,extra,search_text,first_seen,last_seen)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (it.uid, it.kind, it.title, it.abstract, it.authors, it.journal, it.published,
                 it.url, doi, kw, it.source, organ, json.dumps(it.extra, ensure_ascii=False),
                 blob, now, now),
            )
            new += 1
            continue
        if not (row["abstract"] or "") and it.abstract:
            cur.execute("UPDATE items SET abstract=?, search_text=? WHERE uid=?",
                        (it.abstract, blob, row["uid"]))
        cur.execute(
            "UPDATE items SET sources=?, organs=?, doi=COALESCE(doi, ?), last_seen=? WHERE uid=?",
            (add_to_list(row["sources"], it.source), add_to_list(row["organs"], organ), doi, now,
             row["uid"]),
        )
    conn.commit()
    return new


def start_run(conn, source: str, since, until, organ: str = DEFAULT_ORGAN) -> int:
    cur = conn.execute(
        "INSERT INTO ingest_runs(source, organ, started, since, until) VALUES(?,?,?,?,?)",
        (source, organ, now_iso(), str(since), str(until)),
    )
    conn.commit()
    return cur.lastrowid


def finish_run(conn, run_id: int, status: str, seen: int, new: int, error: str | None = None):
    conn.execute(
        "UPDATE ingest_runs SET finished=?, status=?, n_seen=?, n_new=?, error=? WHERE id=?",
        (now_iso(), status, seen, new, error, run_id),
    )
    conn.commit()


def mark_stale_runs(conn) -> int:
    """Ejecuciones que quedaron 'running' porque el worker se reinició o se apagó."""
    cur = conn.execute(
        "UPDATE ingest_runs SET status='error', finished=?, "
        "error='Interrumpida: el worker se reinició' WHERE status='running'", (now_iso(),))
    conn.commit()
    return cur.rowcount


class StateStore:
    """Estado persistente para colectores que retoman cargas largas."""

    def __init__(self, conn):
        self.conn = conn

    def get(self, key: str) -> str | None:
        return get_state(self.conn, key)

    def set(self, key: str, value: str) -> None:
        set_state(self.conn, key, value)


def get_state(conn, key: str) -> str | None:
    row = conn.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def set_state(conn, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO state(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
    conn.commit()
