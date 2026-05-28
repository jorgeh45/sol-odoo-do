"""
DGII RNC API - Microservicio local para consultas de RNC/Cédula
Descarga el archivo oficial DGII_RNC.zip, lo parsea y lo expone vía REST.

Endpoints compatibles con l10n_do_dgii_rnc:
  GET /api/rnc/{rnc}       → búsqueda exacta (retorna dict o lista[dict])
  GET /api/vat?q={query}   → búsqueda parcial por RNC (retorna lista[dict])
  GET /api/name?q={query}  → búsqueda por nombre (retorna lista[dict])
  GET /health              → estado del servicio
  POST /api/reload         → fuerza re-descarga del archivo DGII
"""

import io
import logging
import os
import sqlite3
import threading
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional

import requests
from fastapi import FastAPI, HTTPException, Query, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
# URLs candidatas — se prueban en orden hasta que una funcione
_DGII_URL_CANDIDATES = [
    os.getenv("DGII_RNC_URL", ""),
    "https://dgii.gov.do/app/WebApps/Consultas/RNC/DGII_RNC.zip",
    "http://dgii.gov.do/app/WebApps/Consultas/RNC/DGII_RNC.zip",
    "https://www.dgii.gov.do/app/WebApps/Consultas/RNC/DGII_RNC.zip",
]
# Eliminar vacíos y deduplicar conservando orden
DGII_URLS = list(dict.fromkeys(u for u in _DGII_URL_CANDIDATES if u))

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-DO,es;q=0.9,en;q=0.8",
    "Referer": "https://dgii.gov.do/",
}
DB_PATH = Path(os.getenv("DB_PATH", "/data/dgii_rnc.db"))
DOWNLOAD_TIMEOUT = int(os.getenv("DOWNLOAD_TIMEOUT", "120"))
SEARCH_LIMIT = int(os.getenv("SEARCH_LIMIT", "20"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("dgii-api")

_reload_lock = threading.Lock()
_db_ready = False


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    global _db_ready
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not DB_PATH.exists():
        log.info("No existe BD local. Descargando archivo DGII…")
        try:
            _download_and_load()
            _db_ready = True
        except Exception as e:
            log.error("Error al cargar archivo DGII en startup: %s", e)
            log.warning("El servicio arrancará sin datos. Use POST /api/reload para reintentar.")
    else:
        log.info("BD DGII encontrada en %s", DB_PATH)
        _db_ready = True
    yield


app = FastAPI(title="DGII RNC API", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Parser del archivo DGII
# ---------------------------------------------------------------------------

def _parse_line(line: str) -> Optional[dict]:
    """
    Parsea una línea del archivo DGII_RNC.TXT.

    DGII publica dos formatos históricos:
      1. Pipe-delimited: RNC|NOMBRE|NOMBRE_COM|CATEGORIA|REGIMEN|ESTADO|...
      2. Fixed-width:    RNC(11) NOMBRE(150) NOMBRE_COM(150) CATEGORIA(30)
                         REGIMEN(30) ESTADO(30) ACTIVIDAD(100) ADMIN_LOCAL(100)

    Detectamos automáticamente cuál es.
    """
    line = line.rstrip("\r\n")
    if not line.strip():
        return None

    if "|" in line:
        # ── Pipe-delimited ──────────────────────────────────────────────────
        # Formato real del archivo DGII (11 campos):
        # 0:RNC | 1:NOMBRE | 2:NOMBRE_COM | 3:CATEGORIA |
        # 4:? | 5:? | 6:? | 7:? |
        # 8:FECHA_REGISTRO | 9:ESTADO | 10:REGIMEN_PAGOS
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 2:
            return None
        rnc = parts[0]
        if not rnc or not rnc.isdigit() or len(rnc) not in (9, 11):
            return None

        def _get(idx):
            return parts[idx].strip() if len(parts) > idx else ""

        return {
            "rnc": rnc,
            "nombre": _get(1),
            "nombre_comercial": _get(2),
            "categoria": _get(3),
            "actividad_economica": _get(4),
            "administracion_local": _get(5),
            "fecha_registro": _get(8),
            "estado": _get(9),
            "regimen_pagos": _get(10),
        }
    else:
        # ── Fixed-width ─────────────────────────────────────────────────────
        if len(line) < 11:
            return None
        rnc = line[0:11].strip()
        if not rnc or not rnc.isdigit():
            return None
        return {
            "rnc": rnc,
            "nombre": line[11:161].strip() if len(line) > 11 else "",
            "nombre_comercial": line[161:311].strip() if len(line) > 161 else "",
            "categoria": line[311:341].strip() if len(line) > 311 else "",
            "regimen_pagos": line[341:371].strip() if len(line) > 341 else "",
            "estado": line[371:401].strip() if len(line) > 371 else "",
            "actividad_economica": line[401:501].strip() if len(line) > 401 else "",
            "administracion_local": line[501:601].strip() if len(line) > 501 else "",
        }


def _download_and_load():
    """Descarga DGII_RNC.zip, extrae el TXT y lo carga en SQLite."""
    global _db_ready

    with _reload_lock:
        raw = None
        last_err = None
        for url in DGII_URLS:
            try:
                log.info("Intentando descargar desde: %s", url)
                resp = requests.get(
                    url,
                    headers=_BROWSER_HEADERS,
                    timeout=DOWNLOAD_TIMEOUT,
                    allow_redirects=True,
                )
                resp.raise_for_status()
                raw = resp.content
                log.info("Descarga exitosa desde: %s", url)
                break
            except Exception as e:
                log.warning("Falló %s: %s", url, e)
                last_err = e

        if raw is None:
            raise RuntimeError(f"No se pudo descargar el archivo DGII de ninguna URL. Último error: {last_err}")
        log.info("Descarga completa (%.1f MB). Extrayendo ZIP…", len(raw) / 1_048_576)

        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            txt_names = [n for n in zf.namelist() if n.upper().endswith(".TXT")]
            if not txt_names:
                raise ValueError(f"No se encontró archivo TXT en el ZIP. Contenido: {zf.namelist()}")
            txt_name = txt_names[0]
            log.info("Usando archivo: %s", txt_name)
            content_bytes = zf.read(txt_name)

        # Detectar encoding
        for enc in ("latin-1", "utf-8", "cp1252"):
            try:
                text = content_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = content_bytes.decode("latin-1", errors="replace")

        lines = text.splitlines()
        log.info("Líneas totales en el archivo: %d", len(lines))

        # Crear BD temporal y luego reemplazar la definitiva
        tmp_path = DB_PATH.with_suffix(".tmp")
        conn = sqlite3.connect(str(tmp_path))
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS rnc (
                    rnc                  TEXT PRIMARY KEY,
                    nombre               TEXT,
                    nombre_comercial     TEXT,
                    categoria            TEXT,
                    actividad_economica  TEXT,
                    administracion_local TEXT,
                    fecha_registro       TEXT,
                    estado               TEXT,
                    regimen_pagos        TEXT
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_nombre ON rnc (nombre)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_nombre_upper ON rnc (UPPER(nombre))")

            batch = []
            loaded = 0
            skipped = 0

            for line in lines:
                rec = _parse_line(line)
                if not rec:
                    skipped += 1
                    continue
                batch.append((
                    rec["rnc"],
                    rec["nombre"],
                    rec["nombre_comercial"],
                    rec["categoria"],
                    rec["actividad_economica"],
                    rec["administracion_local"],
                    rec.get("fecha_registro", ""),
                    rec["estado"],
                    rec["regimen_pagos"],
                ))
                if len(batch) >= 5000:
                    conn.executemany("INSERT OR REPLACE INTO rnc VALUES (?,?,?,?,?,?,?,?,?)", batch)
                    loaded += len(batch)
                    batch = []

            if batch:
                conn.executemany("INSERT OR REPLACE INTO rnc VALUES (?,?,?,?,?,?,?,?,?)", batch)
                loaded += len(batch)

            conn.commit()
            log.info("Cargados %d registros (%d líneas omitidas).", loaded, skipped)
        finally:
            conn.close()

        # Reemplazar BD activa
        tmp_path.replace(DB_PATH)
        _db_ready = True
        log.info("BD actualizada en %s", DB_PATH)


# ---------------------------------------------------------------------------
# Helpers DB
# ---------------------------------------------------------------------------

def _get_conn() -> sqlite3.Connection:
    if not _db_ready or not DB_PATH.exists():
        raise HTTPException(503, detail="Base de datos DGII no disponible. Use POST /api/reload.")
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def _row_to_dict(row) -> dict:
    return {
        "rnc": row["rnc"],
        "nombre": row["nombre"] or "",
        "nombre_comercial": row["nombre_comercial"] or "",
        "categoria": row["categoria"] or "",
        "actividad_economica": row["actividad_economica"] or "",
        "administracion_local": row["administracion_local"] or "",
        "fecha_registro": row["fecha_registro"] or "",
        "estado": row["estado"] or "",
        "regimen_pagos": row["regimen_pagos"] or "",
    }


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
def health():
    count = 0
    if _db_ready and DB_PATH.exists():
        with _get_conn() as conn:
            count = conn.execute("SELECT COUNT(*) FROM rnc").fetchone()[0]
    return {
        "status": "ok" if _db_ready else "initializing",
        "db_ready": _db_ready,
        "records": count,
        "db_path": str(DB_PATH),
    }


@app.get("/api/rnc/{rnc}")
def get_by_rnc(rnc: str):
    """Búsqueda exacta por RNC/Cédula. Retorna dict o lista[dict]."""
    rnc = rnc.strip()
    with _get_conn() as conn:
        row = conn.execute("SELECT * FROM rnc WHERE rnc = ?", (rnc,)).fetchone()
    if not row:
        raise HTTPException(404, detail=f"RNC {rnc} no encontrado.")
    return _row_to_dict(row)


@app.get("/api/vat")
def search_by_vat(
    q: str = Query(..., min_length=1, description="RNC o Cédula (parcial o completo)"),
    limit: int = Query(SEARCH_LIMIT, ge=1, le=100),
):
    """Búsqueda parcial por RNC/Cédula. Retorna lista[dict]."""
    q = q.strip()
    with _get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM rnc WHERE rnc LIKE ? LIMIT ?",
            (f"{q}%", limit),
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


@app.get("/api/name")
def search_by_name(
    q: str = Query(..., min_length=2, description="Nombre o parte del nombre"),
    limit: int = Query(SEARCH_LIMIT, ge=1, le=100),
):
    """Búsqueda por nombre (contiene). Retorna lista[dict]."""
    q = q.strip().upper()
    with _get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM rnc WHERE UPPER(nombre) LIKE ? OR UPPER(nombre_comercial) LIKE ? LIMIT ?",
            (f"%{q}%", f"%{q}%", limit),
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


@app.post("/api/reload")
def reload_dgii(background_tasks: BackgroundTasks):
    """Fuerza la re-descarga y recarga del archivo DGII_RNC.zip."""
    if _reload_lock.locked():
        return {"status": "already_running", "message": "Ya hay una recarga en progreso."}

    def _bg():
        global _db_ready
        try:
            _db_ready = False
            _download_and_load()
        except Exception as e:
            log.error("Error en reload background: %s", e)

    background_tasks.add_task(_bg)
    return {"status": "started", "message": "Recarga iniciada en segundo plano. Consulta /health para ver el estado."}
