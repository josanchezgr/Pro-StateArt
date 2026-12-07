"""Búsqueda semántica con multilingual-e5-small (ONNX Runtime, solo CPU).

El indexador convierte título + resumen en un vector y lo guarda en un SQLite aparte
(junto a la base principal). El dashboard carga los vectores en memoria y compara.
Se puede borrar el archivo de vectores en cualquier momento: se vuelve a generar.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
from pathlib import Path
from typing import Callable

import numpy as np

log = logging.getLogger("prostata.semantic")

MODEL_ID = "intfloat/multilingual-e5-small"
REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"   # fija: otro modelo exige reindexar
ONNX_FILE = "onnx/model.onnx"
DIM = 384
MAX_TOKENS = 512
BATCH = 8
CHUNK = 512        # registros entre cada guardado: si se interrumpe, continúa desde ahí
MAX_CHARS = 4000   # más texto del que cabe en 512 tokens; solo evita tokenizar de más

# Longitud del texto indexado: si cambia (p. ej. llega un resumen que faltaba), se recalcula.
CHARS_SQL = "length(i.title) + length(coalesce(i.abstract, ''))"

SCHEMA = """
CREATE TABLE IF NOT EXISTS emb.embeddings (
    seq     INTEGER PRIMARY KEY AUTOINCREMENT,  -- permite al dashboard leer solo lo nuevo
    item_id INTEGER NOT NULL UNIQUE,
    chars   INTEGER NOT NULL,
    vec     BLOB NOT NULL                       -- float16, normalizado
);
"""


def embeddings_path(db_path: str) -> str:
    return os.environ.get("EMBEDDINGS_PATH", str(Path(db_path).with_name("embeddings_e5small.db")))


class E5Embedder:
    """Devuelve vectores normalizados. e5 exige los prefijos 'query: ' y 'passage: '."""

    def __init__(self, threads: int | None = None):
        # Importaciones diferidas: el resto del proyecto funciona sin estas librerías.
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        def fetch(name: str) -> str:
            try:   # ya descargado: no hace falta red
                return hf_hub_download(MODEL_ID, name, revision=REVISION, local_files_only=True)
            except Exception:
                log.info("Descargando %s de %s (solo la primera vez)", name, MODEL_ID)
                return hf_hub_download(MODEL_ID, name, revision=REVISION)

        self.tok = Tokenizer.from_file(fetch("onnx/tokenizer.json"))
        self.tok.enable_truncation(MAX_TOKENS)
        self.tok.enable_padding(pad_id=self.tok.token_to_id("<pad>"), pad_token="<pad>")
        opts = ort.SessionOptions()
        if threads:
            opts.intra_op_num_threads = threads
        self.session = ort.InferenceSession(fetch(ONNX_FILE), opts, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}

    def _encode(self, texts: list[str]) -> np.ndarray:
        enc = self.tok.encode_batch(texts)
        ids = np.array([e.ids for e in enc], dtype=np.int64)
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self.inputs:
            feed["token_type_ids"] = np.zeros_like(ids)
        hidden = self.session.run(None, feed)[0]
        # Promedio de los tokens reales (sin relleno) y normalización: coseno = producto punto.
        m = mask[:, :, None].astype(np.float32)
        v = (hidden * m).sum(1) / m.sum(1)
        return v / np.linalg.norm(v, axis=1, keepdims=True)

    def passages(self, texts: list[str]) -> np.ndarray:
        return self._encode([f"passage: {t}" for t in texts])

    def query(self, text: str) -> np.ndarray:
        return self._encode([f"query: {text}"])[0]


# ---------- indexación (escritura) ----------
def connect_indexer(db_path: str, emb_path: str) -> sqlite3.Connection:
    """Base principal en solo lectura + base de vectores en escritura."""
    conn = sqlite3.connect(Path(db_path).resolve().as_uri(), uri=True, timeout=60)
    conn.execute("ATTACH DATABASE ? AS emb", (Path(emb_path).resolve().as_uri(),))
    conn.execute("PRAGMA emb.journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def pending_ids(conn) -> list[int]:
    """Registros sin vector o cuyo texto cambió. Los más recientes primero."""
    rows = conn.execute(
        f"SELECT i.id FROM items i LEFT JOIN emb.embeddings e ON e.item_id = i.id "
        f"WHERE e.item_id IS NULL OR e.chars != {CHARS_SQL} "
        f"ORDER BY i.published DESC, i.id DESC")
    return [r[0] for r in rows]


def index_pending(conn, embedder, batch: int = BATCH, chunk: int = CHUNK, limit: int | None = None,
                  should_stop: Callable[[], bool] = lambda: False,
                  progress: Callable[[int, int], None] | None = None) -> int:
    conn.execute("DELETE FROM emb.embeddings WHERE item_id NOT IN (SELECT id FROM items)")
    conn.commit()
    ids = pending_ids(conn)[:limit]
    done = 0
    for start in range(0, len(ids), chunk):
        part = ids[start:start + chunk]
        rows = conn.execute(
            f"SELECT i.id, i.title, coalesce(i.abstract, ''), {CHARS_SQL} FROM items i "
            f"WHERE i.id IN ({','.join('?' * len(part))})", part).fetchall()
        rows.sort(key=lambda r: r[3])   # textos de largo parecido juntos: menos relleno, más rápido
        out = []
        for b in range(0, len(rows), batch):
            if should_stop():
                return done
            group = rows[b:b + batch]
            vecs = embedder.passages([f"{t}. {a}"[:MAX_CHARS] for _, t, a, _ in group])
            out += [(r[0], r[3], v.astype(np.float16).tobytes()) for r, v in zip(group, vecs)]
        conn.executemany(
            "INSERT OR REPLACE INTO emb.embeddings(item_id, chars, vec) VALUES(?,?,?)", out)
        conn.commit()
        done += len(out)
        if progress:
            progress(done, len(ids))
    return done


# ---------- consulta (lectura) ----------
class VectorIndex:
    """Vectores en memoria. `refresh` lee solo los agregados desde la última vez."""

    def __init__(self, emb_path: str):
        self.path = Path(emb_path)
        self.ids = np.empty(0, dtype=np.int64)
        self.vecs = np.empty((0, DIM), dtype=np.float32)
        self._pos: dict[int, int] = {}
        self._last = 0
        self._lock = threading.Lock()   # Streamlit comparte el índice entre sesiones

    def __len__(self) -> int:
        return len(self.ids)

    def refresh(self, step: int = 20000) -> int:
        with self._lock:
            if not self.path.exists():
                return len(self)
            conn = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=60)
            try:
                try:
                    count = conn.execute(
                        "SELECT COUNT(*) FROM embeddings WHERE seq > ?", (self._last,)).fetchone()[0]
                except sqlite3.OperationalError:   # el indexador aún no creó la tabla
                    return len(self)
                if not count:
                    return len(self)
                # Se reserva el espacio de una vez para no duplicar memoria en la primera carga.
                n = len(self.ids)
                ids = np.empty(n + count, dtype=np.int64)
                vecs = np.empty((n + count, DIM), dtype=np.float32)
                ids[:n], vecs[:n] = self.ids, self.vecs
                cur = conn.execute(
                    "SELECT seq, item_id, vec FROM embeddings WHERE seq > ? ORDER BY seq LIMIT ?",
                    (self._last, count))
                while rows := cur.fetchmany(step):
                    for seq, item_id, blob in rows:
                        pos = self._pos.get(item_id)
                        if pos is None:
                            pos = self._pos[item_id] = n
                            ids[n] = item_id
                            n += 1
                        vecs[pos] = np.frombuffer(blob, dtype=np.float16)
                        self._last = seq
                self.ids, self.vecs = ids[:n], vecs[:n]
            finally:
                conn.close()
            return len(self)

    def sample(self, n: int, allowed: np.ndarray | None = None,
               seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
        """Muestra aleatoria (reproducible) de ids y vectores."""
        with self._lock:
            ids, vecs = self.ids, self.vecs
        pool = np.arange(len(ids)) if allowed is None else np.flatnonzero(np.isin(ids, allowed))
        if len(pool) > n:
            pool = np.sort(np.random.default_rng(seed).choice(pool, n, replace=False))
        return ids[pool], vecs[pool]

    def vectors_for(self, ids) -> tuple[np.ndarray, np.ndarray]:
        """Vectores de esos ids (se omiten los que no están indexados), en el mismo orden."""
        with self._lock:
            pos = [(int(i), self._pos.get(int(i))) for i in ids]
            pos = [(i, p) for i, p in pos if p is not None]
            return (np.array([i for i, _ in pos], dtype=np.int64),
                    self.vecs[[p for _, p in pos]] if pos else np.empty((0, DIM), np.float32))

    def search(self, qvec: np.ndarray, top: int = 50,
               allowed: np.ndarray | None = None) -> list[tuple[int, float]]:
        """(id, similitud) de los más parecidos; `allowed` restringe a esos ids."""
        with self._lock:
            ids, vecs = self.ids, self.vecs
        if not len(ids):
            return []
        scores = vecs @ qvec.astype(np.float32)
        if allowed is not None:
            mask = np.isin(ids, allowed)
            ids, scores = ids[mask], scores[mask]
        if not len(ids):
            return []
        top = min(top, len(ids))
        best = np.argpartition(-scores, top - 1)[:top]
        best = best[np.argsort(-scores[best])]
        return [(int(ids[i]), float(scores[i])) for i in best]
