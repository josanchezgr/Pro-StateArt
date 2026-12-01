"""Cliente HTTP con reintentos, backoff y límite de velocidad (cortesía con las APIs)."""
from __future__ import annotations

import logging
import re
import threading
import time

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .config import contact_email

log = logging.getLogger("prostata.http")
# Errores de red a mitad de respuesta (p. ej. "Response ended prematurely" de NCBI).
TRANSIENT = (requests.exceptions.ChunkedEncodingError, requests.exceptions.ConnectionError,
             requests.exceptions.Timeout)
SECRETS = re.compile(r"((?:api_key|apikey|insttoken)=)[^&\s'\")]+", re.IGNORECASE)


def redact(text: str) -> str:
    """Oculta claves en URLs antes de que lleguen a los logs o al dashboard."""
    return SECRETS.sub(r"\1***", text)


class Http:
    def __init__(self, min_interval: float = 0.0, timeout: int = 60, net_retries: int = 5):
        self.min_interval = min_interval
        self.timeout = timeout
        self.net_retries = net_retries
        self._last = 0.0
        self._lock = threading.Lock()
        s = requests.Session()
        retry = Retry(
            total=5,
            backoff_factor=2,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset(["GET", "POST"]),
            respect_retry_after_header=False,   # un Retry-After enorme dejaría colgado al worker
            raise_on_status=False,              # al agotar reintentos, raise_for_status da el HTTPError real
        )
        s.mount("https://", HTTPAdapter(max_retries=retry))
        ua = "prostata-observatorio/0.1"
        if contact_email():
            ua += f" (mailto:{contact_email()})"
        s.headers.update({"User-Agent": ua})
        self.session = s

    def _wait(self) -> None:
        if self.min_interval <= 0:
            return
        with self._lock:
            delta = time.monotonic() - self._last
            if delta < self.min_interval:
                time.sleep(self.min_interval - delta)
            self._last = time.monotonic()

    def _request(self, method: str, url: str, **kw) -> requests.Response:
        for attempt in range(self.net_retries + 1):
            self._wait()
            try:
                r = self.session.request(method, url, timeout=self.timeout, **kw)
                r.raise_for_status()
                return r
            except requests.HTTPError as exc:
                raise requests.HTTPError(redact(str(exc)), response=exc.response) from None
            except TRANSIENT as exc:
                if attempt >= self.net_retries:
                    raise type(exc)(redact(str(exc))) from None
                wait = 2 ** (attempt + 1)
                log.warning("Conexión interrumpida (%s); reintento %d/%d en %ds",
                            type(exc).__name__, attempt + 1, self.net_retries, wait)
                time.sleep(wait)
        raise RuntimeError("inalcanzable")

    def get_json(self, url: str, params: dict | None = None, headers: dict | None = None):
        return self._request("GET", url, params=params, headers=headers).json()

    def post_json(self, url: str, data: dict | None = None):
        return self._request("POST", url, data=data).json()

    def post_bytes(self, url: str, data: dict | None = None) -> bytes:
        return self._request("POST", url, data=data).content
