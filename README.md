# Observatorio de próstata (y otros órganos/temas)

Dashboard que se actualiza solo con artículos y datasets por órgano o tema (hoy: próstata y
citología cervicouterina; se agregan más en `config.yaml`). Tiene tres servicios que
corren en Docker y comparten una base de datos SQLite:

```
Fuentes (APIs)                    worker (cada 24 h)                 dashboard (:8501)
PubMed · Europe PMC · OpenAlex ─► descarga → deduplica → SQLite ──► Streamlit: búsqueda,
Scopus · GEO · GDC · cBioPortal      indexer (cada 10 min)             resumen y análisis
Zenodo                            vectores para la búsqueda semántica
```

- **worker**: consulta las fuentes al arrancar y luego cada 24 horas, y guarda lo nuevo.
- **indexer**: convierte cada registro nuevo en un vector para la búsqueda por significado.
- **dashboard**: la página web, en el puerto 8501.

Índice:

1. [Requisitos](#1-requisitos)
2. [Instalar en un servidor con el respaldo](#2-instalar-en-un-servidor-con-el-respaldo-recomendado)
3. [Instalar desde cero, sin respaldo](#3-instalar-desde-cero-sin-respaldo)
4. [Crear y subir un respaldo nuevo](#4-crear-y-subir-un-respaldo-nuevo)
5. [Publicar el dashboard (HTTPS)](#5-publicar-el-dashboard-https)
6. [Operación diaria](#6-operación-diaria)
7. [Configuración](#7-configuración)
8. [Qué hace cada parte del dashboard](#8-qué-hace-cada-parte-del-dashboard)
9. [Fuentes de datos](#9-fuentes-de-datos)
10. [Desarrollo sin Docker y pruebas](#10-desarrollo-sin-docker-y-pruebas)
11. [Estructura del código](#11-estructura-del-código)
12. [Problemas comunes y limitaciones](#12-problemas-comunes-y-limitaciones)

---

## 1. Requisitos

**Hardware** (medido con unos 430.000 registros):

| Recurso | Mínimo | Recomendado | Por qué |
|---|---|---|---|
| RAM | 4 GB | 8 GB | El dashboard carga todos los vectores en memoria (≈1,5 GB con la búsqueda en uso); el indexador usa ≈1,6 GB mientras trabaja. |
| Disco libre | 10 GB | 20 GB | Base 1,6 GB + vectores 0,35 GB + modelo 0,6 GB + imagen Docker ≈1,5 GB, y la base sigue creciendo. |
| CPU | 2 núcleos | 4 o más | La búsqueda y el indexador usan solo CPU (no hace falta GPU). |

**Software:**

- [Docker](https://docs.docker.com/engine/install/) con el plugin `docker compose` (v2).
- `git`.
- Acceso a internet de salida (las APIs de las fuentes y Hugging Face, de donde se baja el modelo).

En Ubuntu/Debian:

```bash
# Docker (script oficial) y permisos para tu usuario
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER      # cierra la sesión y vuelve a entrar para que tome efecto

# git
sudo apt-get install -y git
```

En Windows: Docker Desktop y Git for Windows.

---

## 2. Instalar en un servidor con el respaldo (recomendado)

El respaldo (`backup.tar.gz`) trae la base con todo lo descargado y los vectores ya calculados.
Así el servidor arranca en minutos en vez de pasar días descargando e indexando. **No está en el
repositorio**: se guarda en Google Drive (pide el enlace al responsable del proyecto).

### 2.1 Descargar el código y el respaldo

```bash
git clone https://github.com/josanchezgr/Pro-StateArt.git prostata-dashboard
cd prostata-dashboard
```

Si el repositorio es privado, `git clone` pide usuario y un
[token de GitHub](https://github.com/settings/tokens) en lugar de la contraseña.

Descarga `backup.tar.gz` de Google Drive y déjalo en la carpeta `prostata-dashboard/`. En un
servidor sin navegador, bájalo en tu equipo y cópialo: `scp backup.tar.gz usuario@servidor:~/prostata-dashboard/`.
Debe pesar cientos de MB (≈870 MB en diciembre de 2026): `ls -lh backup.tar.gz`.

### 2.2 Crear el archivo `.env`

```bash
cp .env.example .env
nano .env                          # completa CONTACT_EMAIL y las claves que tengas
```

El `.env` tiene las claves de las APIs y **no** está en git. Si ya tienes uno de otra máquina,
cópialo por un medio privado (por ejemplo `scp .env usuario@servidor:~/prostata-dashboard/`).
Ver todas las variables en [7.1](#71-variables-de-entorno-env).

### 2.3 Restaurar la base

```bash
tar -xzf backup.tar.gz             # crea la carpeta backup/ con prostata.db y embeddings_e5small.db
docker compose build               # construye la imagen (unos minutos la primera vez)
docker compose create              # crea los contenedores y el volumen de datos, sin arrancarlos

docker compose run --rm --no-deps -v "$PWD/backup:/b:ro" worker sh -c \
  "rm -f /data/*.db-wal /data/*.db-shm && cp /b/prostata.db /b/embeddings_e5small.db /data/ && ls -lh /data"
```

En Windows, usa PowerShell (no Git Bash, que cambia las rutas) y escribe el volumen así:
`-v "${PWD}\backup:/b:ro"`.

Por qué así:

- Los datos viven en un **volumen de Docker** (`prostata_data`), no en la carpeta del proyecto.
  Copiar con `docker compose run` resuelve el nombre real del volumen y copia con el mismo usuario
  del contenedor, así no hay problemas de permisos.
- Se borran los archivos `-wal`/`-shm` que pudiera haber de una instalación anterior: mezclarlos con
  una base nueva la corrompe.
- Si el sistema ya estaba corriendo, primero detenlo: `docker compose stop`.

### 2.4 Arrancar y comprobar

```bash
docker compose up -d
docker compose ps                  # los tres servicios en "Up"; dashboard "(healthy)" tras ~30 s
```

Abre `http://IP-DEL-SERVIDOR:8501`. Deberías ver los mismos totales que en la máquina de origen.
La primera búsqueda tarda más porque descarga el modelo (≈500 MB) y carga los vectores en memoria.

Después puedes borrar la carpeta descomprimida: `rm -rf backup/`.

> **Solo una instalación debe estar descargando.** Si la máquina de origen sigue con el worker
> encendido, las dos gastan la misma cuota semanal de Scopus (y repiten el trabajo). Cuando el
> servidor funcione, en la otra máquina: `docker compose stop worker indexer`.
> La base guarda hasta dónde iba cada fuente, así que el servidor continúa desde ahí.

---

## 3. Instalar desde cero, sin respaldo

```bash
git clone https://github.com/josanchezgr/Pro-StateArt.git prostata-dashboard
cd prostata-dashboard
cp .env.example .env && nano .env
docker compose up -d --build
```

El worker hace la **carga inicial** desde `backfill_since` (1900 en `config.yaml`, es decir, todo).
Tarda muchas horas: PubMed son cientos de miles de registros y Scopus está limitado a 20.000
peticiones por semana. El indexador va detrás generando vectores (≈10–13 registros por segundo en
un i5-12450HX: varios días para todo el corpus). El dashboard muestra lo que ya esté cargado.

Para ver la interfaz sin esperar (datos inventados): `docker compose exec worker python -m
prostata.seed_demo` (se quitan con `--remove`).

---

## 4. Crear y subir un respaldo nuevo

Se hace en la máquina donde está corriendo el sistema (la que tiene los datos al día).

### 4.1 Crear `backup.tar.gz`

Usa la copia "en caliente" de SQLite: es consistente aunque el worker esté escribiendo, así que no
hace falta detener nada. Desde la carpeta del proyecto (sirve igual en PowerShell y en bash):

```bash
# 1. Copia consistente de las dos bases, dentro del volumen
docker compose exec -T worker python -c "import sqlite3; [sqlite3.connect(f'/data/{n}').backup(sqlite3.connect(f'/data/bk_{n}')) for n in ('prostata.db','embeddings_e5small.db')]"

# 2. Sacarlas a la carpeta backup/ del proyecto
mkdir backup
docker compose cp worker:/data/bk_prostata.db backup/prostata.db
docker compose cp worker:/data/bk_embeddings_e5small.db backup/embeddings_e5small.db

# 3. Borrar las copias temporales del volumen
docker compose exec -T worker rm /data/bk_prostata.db /data/bk_embeddings_e5small.db

# 4. Comprimir (≈2 GB → ≈700 MB)
tar -czf backup.tar.gz backup
```

Ni la carpeta `backup/` ni `backup.tar.gz` van al repositorio (están en `.gitignore`).
El modelo (`/data/models`) no se respalda: se descarga solo.

### 4.2 Subirlo a Google Drive

Sube `backup.tar.gz` a la carpeta compartida del proyecto en Google Drive, reemplazando la versión
anterior (o con la fecha en el nombre, si quieres conservar varias). Comparte el enlace solo con
quien vaya a instalar el sistema.

> **Licencias.** La base incluye datos de Scopus y resúmenes con derechos de las editoriales. Las
> condiciones de Elsevier no permiten redistribuir datos de Scopus: el respaldo debe quedar en una
> carpeta **privada**, compartida solo con el equipo.

> **OneDrive.** Si la carpeta del proyecto está en OneDrive, la carpeta `backup/` y el `.tar.gz`
> (≈2,7 GB) se sincronizan. Borra `backup/` después de comprimir.

---

## 5. Publicar el dashboard (HTTPS)

El dashboard **no tiene usuario ni contraseña**. Para uso interno, limita el acceso por red o VPN;
para exponerlo a internet, pon un proxy con HTTPS y autenticación delante.

Ejemplo con [Caddy](https://caddyserver.com) (obtiene el certificado solo); `Caddyfile`:

```
observatorio.tu-dominio.org {
    basic_auth {
        # usuario y hash generado con: caddy hash-password
        equipo $2a$14$...
    }
    reverse_proxy localhost:8501
}
```

Con Nginx, el proxy debe permitir WebSocket (Streamlit lo usa):

```nginx
location / {
    proxy_pass http://127.0.0.1:8501;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_read_timeout 86400;
}
```

Cuando el proxy esté listo, cierra el puerto 8501 al exterior (firewall), o publícalo solo en
local cambiando en `docker-compose.yml` `"8501:8501"` por `"127.0.0.1:8501:8501"`.

Los tres servicios comparten el archivo SQLite, así que deben correr **en la misma máquina**.

---

## 6. Operación diaria

| Para… | Comando |
|---|---|
| Ver el estado | `docker compose ps` |
| Ver qué descarga el worker | `docker compose logs -f worker` |
| Ver el avance del indexador | `docker compose logs -f indexer` |
| Forzar una descarga ahora | `docker compose exec worker python -m prostata.ingest` |
| …solo de una fuente | `docker compose exec worker python -m prostata.ingest --source pubmed` |
| Ver la ecuación de búsqueda de cada base | `docker compose exec worker python -m prostata.equations` |
| Pausar / reanudar el indexador | `docker compose stop indexer` / `docker compose start indexer` |
| Detener / arrancar todo | `docker compose stop` / `docker compose up -d` |
| Actualizar el código | `git pull && docker compose up -d --build` |

- Al actualizar el código, los datos no se pierden: están en el volumen `prostata_data`.
  **No uses** `docker compose down -v`: la opción `-v` borra el volumen con toda la base.
- Si solo cambiaste el dashboard: `docker compose up -d --build --no-deps dashboard` (no
  interrumpe al worker).
- Cambios en `config.yaml` requieren reconstruir: el archivo va dentro de la imagen.
- Respaldo periódico: ver [4.1](#41-crear-backuptargz).

---

## 7. Configuración

### 7.1 Variables de entorno (`.env`)

Plantilla en `.env.example`. Después de cambiar el `.env`, recrea los servicios:
`docker compose up -d` (los vuelve a crear con los valores nuevos).

| Variable | Para qué | Si falta |
|---|---|---|
| `CONTACT_EMAIL` | Se envía a NCBI y OpenAlex para identificar el tráfico. | Funciona, pero NCBI puede limitar. |
| `NCBI_API_KEY` | PubMed y GEO pasan de 3 a 10 peticiones por segundo. | Carga inicial ≈3 veces más lenta. |
| `OPENALEX_API_KEY` | Clave de OpenAlex. | Usa el acceso público. |
| `SCOPUS_API_KEY` | Activa Scopus (gratis en [dev.elsevier.com](https://dev.elsevier.com)). | Scopus no se consulta. |
| `SCOPUS_INSTTOKEN` | Acceso institucional a Scopus: trae resúmenes y palabras clave. | Solo título, revista, fecha, DOI y primer autor. |
| `INGEST_INTERVAL_HOURS` | Cada cuánto descarga novedades el worker (24). | 24 |
| `INDEX_INTERVAL_MINUTES` | Cada cuánto busca el indexador registros sin vector (10). | 10 |
| `INDEX_THREADS` | Núcleos del indexador; 0 = todos (8). | Todos |

Los nombres distinguen mayúsculas: `SCOPUS_API_KEY`, no `Scopus_API_KEY`.

### 7.2 `config.yaml`

Tiene dos partes: lo **común** a todos los órganos/temas y la sección **`organs:`**, con lo propio
de cada uno. Hoy hay dos: `prostata` y `citologia` (citología cervicouterina).

Común:

- **`backfill_since`**: desde qué fecha se carga el histórico. Si lo haces más antiguo que lo ya
  cargado, el worker descarga solo el tramo que falta.
- **`overlap_days`**: días que se vuelven a consultar en cada pasada (cubre retrasos de indexación).
- **`sources`**: cada fuente con `enabled` y `max_items` (tope por ejecución).
- **`keyword_stoplist`**: etiquetas demasiado genéricas que se ocultan en los gráficos.

Por órgano (`organs.<clave>`):

- **`name`**: nombre en el selector del dashboard.
- **`search`**: la ecuación de búsqueda, una sola, que se traduce a la sintaxis de cada base.
  Dentro de un bloque los términos van con OR; entre bloques, AND; `exclude` va con NOT.
  ```yaml
  search:
    concepts:
      - [prostate, prostatic, prostatectomy, prostatitis]
      - [deep learning, machine learning]          # 2.º bloque: AND
    exclude: [rat, mice]
  ```
  Para datasets (GEO, Zenodo) solo cuenta el primer bloque.
  Para ver cómo queda en cada base: `python -m prostata.equations --organ citologia`.
- **`mesh_terms`**: descriptores MeSH extra para PubMed.
- **`gdc_primary_site`** y **`cbioportal_match`**: cómo reconocer los proyectos del órgano en GDC
  y en cBioPortal. Si faltan, esas fuentes no corren para ese órgano.
- **`topics`**: los "temas rápidos" del filtro lateral y de la vista Temas.
- **`sources`** (opcional): cambia la config común de una fuente solo para ese órgano. Por ejemplo,
  citología tiene Scopus apagado para no competir por la cuota semanal con la carga de próstata.

**Agregar un órgano o tema**: copia un bloque de `organs:`, cambia la clave (sin tildes ni
espacios, p. ej. `mama`) y la ecuación, reconstruye la imagen y reinicia el worker
(`docker compose up -d --build`). El worker hace la carga inicial de ese órgano sin repetir la de
los demás, y el órgano aparece en el selector de la parte superior del dashboard.

- Todo queda en la misma base. Un artículo que traen dos búsquedas se guarda una vez y queda
  marcado con ambos órganos (columna `organs`), así que aparece en los dos.
- No cambies la clave de un órgano ya cargado: es la marca que llevan sus registros.
- Una base de la versión anterior (sin órganos) se migra sola la primera vez que se abre: todo lo
  cargado queda como `prostata` y cada fuente sigue desde donde iba.

---

## 8. Qué hace cada parte del dashboard

**Selector de órgano/tema** (arriba): cambia todo el dashboard al órgano elegido, con sus temas
rápidos. Entre paréntesis, cuántos registros tiene. "Todos" junta los órganos.

**Filtros (barra lateral)**: tipo (artículo/dataset), fuente, temas rápidos, palabras clave
(cualquiera/todas), excluir palabras, años de publicación y "agregados en los últimos 7/30 días".
Todo el dashboard los respeta. El número junto a cada fuente es cuántos registros tiene.

**🔎 Preguntar** (búsqueda semántica): escribes lo que buscas en español o inglés y los registros se
ordenan por parecido de significado con su título y resumen.

- El modelo es `intfloat/multilingual-e5-small` (ONNX, CPU).
- **Mapa de resultados**: tu consulta (rombo) en el centro y los resultados alrededor. Cuanto más
  cerca del rombo, más parecido (el orden de distancia es exactamente el de la similitud); los
  resultados parecidos entre sí quedan del mismo lado. "Mostrar subtemas" los agrupa con k-means
  y muestra sus etiquetas distintivas. Clic en un punto para ver su ficha.
- **Tabla de resultados**: clic en una fila para ver el resumen; botón para descargar CSV.
- Es un ranking, no un filtro: siempre devuelve resultados, aunque ninguno trate el tema. No
  reemplaza la ecuación de búsqueda de una revisión sistemática.

**Resumen**: publicaciones por año, palabras clave más frecuentes y registros por fuente.

**Análisis** (cada vista se calcula al elegirla y queda en caché una hora):

- *Temas*: evolución de cada tema por año y cruce entre temas. Es la más lenta (≈1 minuto con
  todo el corpus).
- *Palabras emergentes*: etiquetas que más crecieron en los últimos 3 años frente a los 3 anteriores.
- *Revistas y autores*, *Tipos de publicación* (clasificación de PubMed) y *Datasets*.
- *Mapa semántico*: una muestra de registros proyectada en 2D (t-SNE). "Mostrar grupos" colorea los
  grupos que arma k-means y los describe con sus etiquetas distintivas.

---

## 9. Fuentes de datos

| Fuente | Tipo | Qué aporta | Requiere |
|---|---|---|---|
| PubMed | artículos | resumen, MeSH, autores, DOI | — (`NCBI_API_KEY` recomendado) |
| Europe PMC | artículos | preprints (bioRxiv, medRxiv…) que PubMed no tiene | — |
| OpenAlex | artículos | ACM, IEEE, JMIR, MDPI, Nature, Sage, ScienceDirect, SpringerNature, Taylor & Francis, Wiley (cada registro queda con el nombre de su editorial) | — |
| Scopus | artículos | ≈440.000 resultados; sin acceso institucional no trae resumen | `SCOPUS_API_KEY` |
| GEO | datasets | series de expresión y omics | — |
| GDC | datasets | proyectos del órgano (TCGA-PRAD, TCGA-CESC…) | — |
| cBioPortal | datasets | estudios del órgano | — |
| Zenodo | datasets | datasets de grupos de investigación | — |

- **Duplicados**: el mismo artículo llegado por varias fuentes se guarda una vez (se compara por
  PMID y DOI) y se anotan todas sus fuentes.
- **Scopus**: sin acceso institucional la API permite 25 resultados por petición, sin paginar con
  cursor y solo los primeros 5.000 de cada búsqueda. El recolector parte la búsqueda por año y, si
  un año tiene más de 5.000, por fecha de carga en Scopus. La carga completa necesita ≈18.000
  peticiones de una cuota de 20.000 por semana; si se agota, guarda los años terminados y continúa
  en la siguiente pasada.
- **Resúmenes que faltan**: OpenAlex no entrega los de Elsevier y Springer Nature; PubMed no los
  tiene en artículos antiguos (antes de 1975 casi ninguno), cartas, comentarios y editoriales. Esos
  registros se buscan solo por su título.

---

## 10. Desarrollo sin Docker y pruebas

```bash
python -m venv .venv
.venv\Scripts\activate                       # Windows (en Linux/Mac: source .venv/bin/activate)
pip install -r requirements.txt
python -m prostata.ingest --max-items 500    # descarga de prueba
python -m prostata.indexer --once --limit 1000
streamlit run app/streamlit_app.py
```

Las pruebas automáticas (`tests/`, con pytest) no están en el repositorio: se mantienen solo en la
máquina de desarrollo. Para correrlas ahí: `pip install -r requirements-dev.txt && pytest`
(no usan internet).

- La base va por defecto a `data/prostata.db`; se cambia con `DB_PATH`. **En OneDrive, pon la base
  fuera** (`set DB_PATH=C:\datos\prostata.db`): SQLite se lleva mal con la sincronización.
- Otras variables: `CONFIG_PATH` (otro `config.yaml`), `EMBEDDINGS_PATH` (otra ubicación de los
  vectores), `IMPORTS_DIR` (otra carpeta de RIS).
- Opciones de la ingesta: `--organ citologia` (solo ese órgano; por defecto, todos),
  `--source pubmed geo` (solo esas), `--since 2024-01-01`, `--full`
  (ignorar el historial y recargar desde `backfill_since`), `--max-items N`.

**Añadir una fuente**: una clase que herede de `Collector` en `prostata/collectors/`, que devuelva
objetos `Item` desde `collect(since, until)`; regístrala en `collectors/__init__.py` y añade su
bloque en `config.yaml`.

---

## 11. Estructura del código

```
config.yaml               qué buscar, de dónde, temas y topes
docker-compose.yml        los tres servicios y el volumen de datos
Dockerfile                imagen única para los tres servicios
.env.example              plantilla de variables (copiar a .env)

prostata/
  collectors/             un archivo por fuente (descarga + lectura de la respuesta)
  equations.py            traduce la ecuación a la sintaxis de cada base
  db.py                   esquema SQLite, inserción con deduplicación, estado
  ingest.py               orquesta las fuentes (incremental, tolerante a fallos)
  scheduler.py            bucle del worker
  semantic.py             modelo e5, vectores y búsqueda
  indexer.py              bucle del indexador
  queries.py              filtros y totales del dashboard
  analytics.py            cálculos de Análisis y de los mapas
  seed_demo.py            datos inventados para probar la interfaz

app/
  streamlit_app.py        página principal: filtros, búsqueda y resumen
  analysis_tab.py         pestaña Análisis
  charts.py               gráficos (Altair)

```

---

## 12. Problemas comunes y limitaciones

| Síntoma | Causa y solución |
|---|---|
| No está `backup.tar.gz` | No va en el repositorio: descárgalo de Google Drive ([2.1](#21-descargar-el-código-y-el-respaldo)). |
| El dashboard dice que la base no existe | Falta restaurar el respaldo ([2.3](#23-restaurar-la-base)) o el worker aún no crea la base. |
| Scopus no aparece en los registros del worker | Revisa que la variable se llame exactamente `SCOPUS_API_KEY` y recrea: `docker compose up -d worker`. |
| Scopus: error 429 | Se agotó la cuota semanal (20.000 peticiones). El worker continúa solo la semana siguiente. |
| La primera búsqueda tarda | Descarga del modelo y carga de los vectores en memoria; las siguientes son rápidas. |
| "Temas" tarda casi un minuto | Recorre todo el corpus; después queda en caché una hora. |
| El servidor se queda sin memoria | Baja `INDEX_THREADS` o pausa el indexador cuando no haya pendientes. |

Limitaciones:

- Web of Science no tiene API abierta y no se consulta. El código sabe leer archivos RIS exportados
  a mano (fuente `imports`, desactivada en `config.yaml`); para usarla habría que activarla y montar
  una carpeta con los `.ris` en `/data/imports` del worker.
- OpenAlex cubre las editoriales con título y DOI, pero no es idéntico a buscar en el sitio de
  cada una. Para una revisión sistemática reproducible, usa la ecuación en cada sitio y exporta RIS.
- OpenAlex incremental filtra por fecha de publicación: algo publicado hace meses e indexado hoy
  puede no entrar.
- "Agregados en 7 días" mide cuándo entró el registro al sistema; durante una carga inicial todo
  cuenta como nuevo.
- Los datasets de GDC y cBioPortal no siempre traen fecha de publicación: se usa la de ingreso.
- El corpus es mayormente en inglés: filtra con términos en inglés (la búsqueda semántica sí
  entiende español).
