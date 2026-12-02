# Observatorio de próstata

Dashboard que se actualiza solo con artículos y datasets sobre próstata.
Un **worker** consulta las fuentes cada día y guarda lo nuevo en una base de datos; el **dashboard** lee esa base, así que un artículo publicado mañana aparece sin tocar nada.

```
Fuentes (APIs)                  Worker (cada 24 h)              Dashboard
PubMed · Europe PMC   ──►   collectors → dedup → SQLite  ──►  Streamlit :8501
GEO · GDC/TCGA · cBioPortal · Zenodo                          filtros + gráficos
```

## Qué trae

| Fuente | Tipo | Qué aporta |
|---|---|---|
| PubMed | artículos | resumen, MeSH, autores, DOI |
| Europe PMC | artículos | preprints (bioRxiv/medRxiv…) que PubMed no tiene |
| OpenAlex | artículos | una consulta que cubre **ACM, IEEE, JMIR, MDPI, Nature, Sage, ScienceDirect, SpringerNature, Taylor & Francis y Wiley**; cada artículo queda etiquetado con su editorial |
| Scopus | artículos | solo si defines `SCOPUS_API_KEY` en `.env` |
| Importar RIS | artículos | **Web of Science** y cualquier búsqueda manual: exportas un `.ris` a `imports/<fuente>/` (ver `imports/LEEME.txt`) |
| GEO | datasets | series GSE de expresión/omics |
| GDC | datasets | TCGA-PRAD y otros proyectos de próstata |
| cBioPortal | datasets | estudios de próstata |
| Zenodo | datasets | datasets depositados por grupos de investigación |

Los duplicados se eliminan: un mismo artículo que llega por PubMed y por Europe PMC se guarda una vez (clave `pmid:` / `doi:`) y se anotan ambas fuentes.

**Filtros del dashboard:** tipo, fuente, rango de fechas, *temas rápidos* (editables en `config.yaml`), palabras clave libres (cualquiera/todas), excluir palabras, y "agregados en los últimos 7/30 días". Clic en una fila para ver el resumen completo; botón para exportar CSV.

## Búsqueda semántica

La pestaña **"🔎 Preguntar"** recibe una consulta en lenguaje natural (español o inglés) y ordena los registros por parecido de significado con su título y resumen. Respeta los filtros de la barra lateral.

- Modelo: `intfloat/multilingual-e5-small` con ONNX Runtime, en CPU. Se descarga solo la primera vez (unos 500 MB).
- El servicio `indexer` genera los vectores, empezando por lo más reciente. La búsqueda funciona mientras avanza.
- La carga inicial es lenta: en un i5-12450HX se midieron 10 a 13 registros por segundo (7 a 9 horas para 340.000). Se guarda cada 512 registros y continúa donde iba.
- Ver progreso: `docker compose logs -f indexer`. Pausar y reanudar: `docker compose stop indexer` / `docker compose start indexer`.
- Sin Docker: `python -m prostata.indexer`.
- Los vectores viven en `embeddings_e5small.db`, junto a la base principal. Se pueden borrar (se regeneran); es obligatorio hacerlo si cambias de modelo.
- Es un ranking, no un filtro exacto: no reemplaza la ecuación de búsqueda de una revisión sistemática.

## Análisis

La pestaña **"Análisis"** respeta los filtros laterales: evolución y cruce de temas, palabras clave emergentes, revistas y autores, tipos de publicación (PubMed), datasets por tipo y organismo, y un mapa semántico (muestra de registros indexados, t-SNE y k-means). Cada vista se calcula al elegirla y queda en caché una hora; la de temas es la más lenta (cerca de un minuto con todo el corpus).

## Ecuación de búsqueda

Se escribe **una vez** en `config.yaml` (sección `search`): bloques de conceptos (OR dentro del bloque, AND entre bloques) y términos a excluir. El sistema la traduce a la sintaxis de PubMed, Europe PMC, OpenAlex, Scopus y WoS, y la pestaña **"Ecuación de búsqueda"** del dashboard (o `python -m prostata.equations`) muestra la versión lista para pegar en ACM, IEEE, ScienceDirect, Wiley, etc.

```yaml
search:
  concepts:
    - [prostate, prostatic, prostatectomy, prostatitis]
    - [deep learning, machine learning, artificial intelligence]   # 2.º concepto: AND
  exclude: [rat, mice]
```
Para GEO y Zenodo solo cuenta el primer bloque (si no, casi no saldrían datasets).

El mismo artículo llegado por varias fuentes (se compara por DOI/PMID) se guarda una vez con todas sus fuentes.

## Ejecutar con Docker (recomendado, es lo mismo que irá al servidor)

```bash
cp .env.example .env        # pon tu correo y, si puedes, una NCBI_API_KEY
docker compose up -d --build
```

- Dashboard: http://localhost:8501
- Al arrancar, el worker hace la **carga inicial** (desde `backfill_since`, 2015 por defecto). Con PubMed son varios miles de peticiones: calcula de 30 a 90 minutos sin API key. El dashboard muestra lo que ya esté cargado mientras avanza.
- Después busca novedades cada `INGEST_INTERVAL_HOURS` (24).
- Ver progreso: `docker compose logs -f worker`
- Forzar una ingesta ya: `docker compose exec worker python -m prostata.ingest`
- Los datos viven en el volumen `prostata_data`, no se pierden al reconstruir la imagen.

## Ejecutar sin Docker

```bash
python -m venv .venv && .venv\Scripts\activate      # Windows
pip install -r requirements.txt
python -m prostata.ingest --max-items 500           # prueba rápida
streamlit run app/streamlit_app.py
```

Sin internet, para ver la interfaz: `python -m prostata.seed_demo` (registros sintéticos; se quitan con `--remove`).

> **OneDrive:** esta carpeta está sincronizada. SQLite no se lleva bien con OneDrive (bloqueos y archivos `-wal`). Si corres sin Docker, apunta la base fuera de OneDrive: `set DB_PATH=C:\datos\prostata.db`.

## Configuración (`config.yaml`)

Términos de búsqueda, fecha de inicio, fuentes activas, topes por fuente, temas rápidos y etiquetas MeSH a ocultar. Para traer **todo** el histórico pon `backfill_since: "1990-01-01"` y sube `max_items`.

## Despliegue en servidor

1. Copiar el proyecto, crear `.env`, `docker compose up -d --build`.
2. Poner un proxy inverso (Caddy o Nginx) delante del puerto 8501 con HTTPS. Streamlit usa WebSocket: el proxy debe permitirlo. El dashboard no tiene login; si es de uso interno, restringe por red/VPN o añade autenticación en el proxy.
3. Respaldos: copiar el volumen o ejecutar `sqlite3 /data/prostata.db ".backup /data/backup.db"`.
4. Dashboard y worker comparten el archivo SQLite, así que deben correr **en la misma máquina**. Si algún día necesitas separarlos, el paso natural es PostgreSQL: solo cambian `prostata/db.py` y `prostata/queries.py`.

## Estructura

```
config.yaml            qué buscar y de dónde
prostata/collectors/   un archivo por fuente (parser + descarga)
prostata/db.py         esquema, upsert, estado de ingesta
prostata/ingest.py     orquestador (incremental, tolerante a fallos por fuente)
prostata/scheduler.py  bucle del worker
prostata/queries.py    filtros y agregados del dashboard
app/streamlit_app.py   interfaz
tests/                 pytest (parsers con respuestas de ejemplo, filtros, ingesta)
```

**Añadir una fuente:** crea una clase que herede de `Collector` en `prostata/collectors/`, devuelve objetos `Item` desde `collect(since, until)`, regístrala en `collectors/__init__.py` y añade su bloque en `config.yaml`.

## Limitaciones conocidas

- **Web of Science, Scopus y las editoriales no tienen API abierta.** OpenAlex cubre las editoriales con título, resumen y DOI, pero no es idéntico a buscar en el sitio de cada una. Para reproducir la búsqueda exacta de una revisión sistemática, usa la ecuación en el sitio y exporta RIS.
- Scopus con vista STANDARD no trae resumen; la vista COMPLETE necesita acceso institucional.
- OpenAlex y Scopus se probaron solo con respuestas de ejemplo, no contra el servicio real.
- OpenAlex incremental filtra por fecha de publicación: algo publicado hace meses pero indexado hoy no aparece.
- "Agregados en 7 días" mide cuándo entró el registro al sistema; durante la carga inicial todo cuenta como nuevo.
- Los datasets de GDC y cBioPortal no siempre traen fecha de publicación: se usa la fecha en que entraron al sistema.
- El corpus es mayormente en inglés: filtra con términos en inglés.
- Si una carga inicial se interrumpe, se repite desde `backfill_since` (lo ya guardado no se duplica).
- Pruebas: `pip install -r requirements-dev.txt && pytest`.
