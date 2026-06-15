#!/usr/bin/env python3
"""
odoo_import.py — Importa productos desde export_data/ a Odoo 18.

Características:
  - Checkpoint automático cada 200 productos → reanudar con Ctrl+C o crash
  - Ctrl+C limpio: guarda el checkpoint antes de salir
  - Deduplicación por default_code; si está vacío, por name
  - Idempotente: se puede correr múltiples veces sin duplicar datos

Uso:
    python3 odoo_import.py \\
        --input    export_data \\
        --url      http://localhost:8069 \\
        --db       america \\
        --user     admin \\
        --password admin \\
        [--no-images]   # no subir imágenes
        [--dry-run]     # simular sin escribir
        [--reset]       # ignorar checkpoint y empezar de cero
"""

import argparse
import base64
import csv
import json
import signal
import sys
import time
import xmlrpc.client
from datetime import datetime, timedelta
from pathlib import Path

CHECKPOINT_EVERY = 200   # guardar checkpoint cada N productos
TYPE_MAP = {
    "product": "consu",
    "consu":   "consu",
    "service": "service",
}

# ─── Checkpoint ──────────────────────────────────────────────────────────────

class Checkpoint:
    """Persiste el estado del import para poder reanudar."""

    def __init__(self, path: Path):
        self.path = path
        self.processed_ids: set  = set()   # old_ids ya procesados (creados o saltados)
        self.old_to_new_id: dict = {}       # old_id → new_id en Odoo 18
        self.images_done: set    = set()   # old_ids cuya imagen ya fue subida
        self._dirty = False

    def load(self):
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.processed_ids = set(data.get("processed_ids", []))
            self.old_to_new_id = {int(k): v for k, v in data.get("old_to_new_id", {}).items()}
            self.images_done   = set(data.get("images_done", []))
            print(f"  ↩ Checkpoint cargado: {len(self.processed_ids)} ya procesados, "
                  f"{len(self.images_done)} imágenes ya subidas")
        return self

    def save(self):
        self.path.write_text(json.dumps({
            "saved_at":      datetime.now().isoformat(),
            "processed_ids": list(self.processed_ids),
            "old_to_new_id": self.old_to_new_id,
            "images_done":   list(self.images_done),
        }, ensure_ascii=False), encoding="utf-8")
        self._dirty = False

    def mark(self, old_id: int, new_id=None):
        self.processed_ids.add(old_id)
        if new_id is not None:
            self.old_to_new_id[old_id] = new_id
        self._dirty = True

    def mark_image(self, old_id: int):
        self.images_done.add(old_id)
        self._dirty = True

    def is_done(self, old_id: int) -> bool:
        return old_id in self.processed_ids

    def image_done(self, old_id: int) -> bool:
        return old_id in self.images_done


# ─── Conexión ────────────────────────────────────────────────────────────────

def connect(url, db, user, password):
    url = url.rstrip("/")
    common = xmlrpc.client.ServerProxy(f"{url}/xmlrpc/2/common", allow_none=True)
    print(f"  Conectando a {url} (BD: {db}) …")
    try:
        info = common.version()
        print(f"  Odoo {info.get('server_version', '?')}")
    except Exception:
        pass
    uid = common.authenticate(db, user, password, {})
    if not uid:
        raise SystemExit("✗ Autenticación fallida.")
    print(f"  ✓ uid={uid}")
    models = xmlrpc.client.ServerProxy(f"{url}/xmlrpc/2/object", allow_none=True)
    return uid, models


def rpc(models, db, uid, pw, model, method, args, kwargs=None, retries=3):
    for attempt in range(retries):
        try:
            return models.execute_kw(db, uid, pw, model, method, args, kwargs or {})
        except xmlrpc.client.Fault as e:
            raise RuntimeError(f"RPC {model}.{method}: {e.faultString}") from e
        except Exception as e:
            if attempt < retries - 1:
                wait = 5 * (attempt + 1)
                print(f"\n  ⚠ Error transitorio ({e}), reintentando en {wait}s …")
                time.sleep(wait)
            else:
                raise


# ─── Categorías ──────────────────────────────────────────────────────────────

def import_categories(models, db, uid, pw, categories, dry_run=False):
    print("\n[1/3] Importando categorías …")
    existing = rpc(models, db, uid, pw, "product.category", "search_read",
                   [[]], {"fields": ["id", "complete_name"]})
    existing_by_name = {c["complete_name"]: c["id"] for c in existing}

    def level(cat):
        return cat.get("complete_name", "").count(" / ")

    id_map = {}
    created = reused = 0

    for cat in sorted(categories, key=level):
        old_id       = cat["id"]
        complete_name = cat.get("complete_name", cat["name"])
        name         = cat["name"]
        parent_raw   = cat.get("parent_id")

        if complete_name in existing_by_name:
            id_map[old_id] = existing_by_name[complete_name]
            reused += 1
            continue

        new_parent_id = False
        if parent_raw:
            old_parent_id = parent_raw[0] if isinstance(parent_raw, list) else parent_raw
            new_parent_id = id_map.get(old_parent_id, False)

        if dry_run:
            id_map[old_id] = -old_id
            created += 1
            continue

        vals = {"name": name}
        if new_parent_id:
            vals["parent_id"] = new_parent_id
        new_id = rpc(models, db, uid, pw, "product.category", "create", [vals])
        id_map[old_id] = new_id
        existing_by_name[complete_name] = new_id
        created += 1

    print(f"  ✓ Categorías: creadas={created}, reutilizadas={reused}")
    return id_map


# ─── Productos ───────────────────────────────────────────────────────────────

def load_existing_products(models, db, uid, pw):
    print("  Cargando productos existentes en Odoo 18 …")
    records = rpc(models, db, uid, pw,
                  "product.template", "search_read",
                  [[("active", "in", [True, False])]],
                  {"fields": ["default_code", "name"]})
    codes = {r["default_code"] for r in records if r.get("default_code")}
    names = {r["name"].lower()  for r in records if r.get("name")}
    print(f"  → {len(records)} productos en Odoo 18")
    return codes, names


def build_product_vals(row, categ_id_map):
    old_categ_id = row.get("categ_id")
    new_categ_id = categ_id_map.get(int(old_categ_id)) if old_categ_id else False
    product_type = TYPE_MAP.get(row.get("type", "consu"), "consu")

    def optstr(v):
        s = str(v).strip() if v else ""
        return s.replace("\\n", "\n") if s else False

    def optfloat(v, default=0.0):
        try:
            return float(v) if v else default
        except (ValueError, TypeError):
            return default

    def optbool(v):
        if isinstance(v, bool):
            return v
        return str(v).lower() in ("true", "1", "yes")

    vals = {
        "name":             row["name"],
        "type":             product_type,
        "list_price":       optfloat(row.get("list_price")),
        "standard_price":   optfloat(row.get("standard_price")),
        "active":           optbool(row.get("active", True)),
        "sale_ok":          optbool(row.get("sale_ok", True)),
        "purchase_ok":      optbool(row.get("purchase_ok", True)),
        "weight":           optfloat(row.get("weight")),
        "volume":           optfloat(row.get("volume")),
        "available_in_pos": True,
    }
    if row.get("default_code"):
        vals["default_code"] = row["default_code"]
    if row.get("barcode"):
        vals["barcode"] = row["barcode"]
    if new_categ_id:
        vals["categ_id"] = new_categ_id
    for desc_field in ("description", "description_sale", "description_purchase"):
        v = optstr(row.get(desc_field))
        if v:
            vals[desc_field] = v
    return vals


def eta_str(done, total, start_ts):
    elapsed = time.time() - start_ts
    if done == 0:
        return "--:--"
    rate = done / elapsed
    remaining = (total - done) / rate
    return str(timedelta(seconds=int(remaining)))


def import_products(models, db, uid, pw, csv_file, categ_id_map,
                    images_dir, checkpoint, skip_existing=True,
                    include_images=True, dry_run=False):

    print("\n[2/3] Importando productos …")

    existing_codes, existing_names = load_existing_products(models, db, uid, pw)

    with open(csv_file, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    total = len(rows)

    already_done = len(checkpoint.processed_ids)
    pending      = total - already_done
    print(f"  Total CSV: {total} | Ya procesados: {already_done} | Pendientes: {pending}")

    created = skipped = errors = 0
    error_log = []
    start_ts = time.time()

    for i, row in enumerate(rows):
        name    = row.get("name", "").strip()
        code    = row.get("default_code", "").strip()
        old_id  = int(row.get("id", 0))

        # ── Reanudar: saltar lo ya procesado ──
        if checkpoint.is_done(old_id):
            skipped += 1
            continue

        if not name:
            errors += 1
            error_log.append({"old_id": old_id, "reason": "nombre vacío"})
            checkpoint.mark(old_id)
            continue

        # ── Deduplicar contra Odoo ──
        if skip_existing:
            if code and code in existing_codes:
                skipped += 1
                checkpoint.mark(old_id)
                continue
            if not code and name.lower() in existing_names:
                skipped += 1
                checkpoint.mark(old_id)
                continue

        # ── Crear ──
        try:
            vals = build_product_vals(row, categ_id_map)
        except Exception as e:
            errors += 1
            error_log.append({"old_id": old_id, "name": name, "reason": str(e)})
            checkpoint.mark(old_id)
            continue

        if dry_run:
            created += 1
            checkpoint.mark(old_id, -(created))
        else:
            try:
                new_id = rpc(models, db, uid, pw, "product.template", "create", [vals])
                created += 1
                checkpoint.mark(old_id, new_id)
                if code:
                    existing_codes.add(code)
                existing_names.add(name.lower())
            except Exception as e:
                err_str = str(e)
                # Barcode duplicado → reintentar sin barcode
                if "barras" in err_str.lower() or "barcode" in err_str.lower():
                    try:
                        vals_no_bc = {k: v for k, v in vals.items() if k != "barcode"}
                        new_id = rpc(models, db, uid, pw, "product.template", "create", [vals_no_bc])
                        created += 1
                        checkpoint.mark(old_id, new_id)
                        if code:
                            existing_codes.add(code)
                        existing_names.add(name.lower())
                    except Exception as e2:
                        errors += 1
                        error_log.append({"old_id": old_id, "name": name, "code": code, "reason": str(e2)})
                        checkpoint.mark(old_id)
                else:
                    errors += 1
                    error_log.append({"old_id": old_id, "name": name, "code": code, "reason": err_str})
                    checkpoint.mark(old_id)

        # ── Checkpoint periódico ──
        done_now = created + errors
        if done_now > 0 and done_now % CHECKPOINT_EVERY == 0 and not dry_run:
            checkpoint.save()

        # ── Progreso ──
        done = i + 1
        if done % 100 == 0 or done == total:
            eta = eta_str(done - already_done, pending, start_ts) if pending else "0:00:00"
            print(f"  {done}/{total} — ✓{created} ⊘{skipped} ✗{errors}  ETA {eta}   ", end="\r")

    if not dry_run:
        checkpoint.save()

    print(f"\n  ✓ Productos: creados={created}, omitidos={skipped}, errores={errors}")

    # ── Imágenes ──
    images_uploaded = 0
    if include_images and not dry_run:
        print("\n[3/3] Subiendo imágenes …")
        images_dir = Path(images_dir)
        items = [(oid, nid) for oid, nid in checkpoint.old_to_new_id.items()
                 if not checkpoint.image_done(oid) and nid > 0]
        total_img = len(items)
        print(f"  Pendientes de subir: {total_img} imágenes")
        uploaded = missing = img_errors = 0

        for j, (old_id, new_id) in enumerate(items):
            img_path = images_dir / f"{old_id}.jpg"
            if not img_path.exists():
                missing += 1
                checkpoint.mark_image(old_id)
                continue
            try:
                img_b64 = base64.b64encode(img_path.read_bytes()).decode()
                rpc(models, db, uid, pw, "product.template", "write",
                    [[new_id], {"image_1920": img_b64}])
                uploaded += 1
                checkpoint.mark_image(old_id)
            except Exception as e:
                img_errors += 1
                error_log.append({"old_id": old_id, "new_id": new_id, "reason": f"imagen: {e}"})

            if (j + 1) % CHECKPOINT_EVERY == 0:
                checkpoint.save()
            if (j + 1) % 50 == 0 or (j + 1) == total_img:
                print(f"  {j+1}/{total_img} — subidas={uploaded} sin_img={missing}", end="\r")
            time.sleep(0.02)

        checkpoint.save()
        print(f"\n  ✓ Imágenes: subidas={uploaded}, sin archivo={missing}, errores={img_errors}")
        images_uploaded = uploaded
    elif not include_images:
        print("\n[3/3] Imágenes omitidas (--no-images)")

    return created, skipped, errors, error_log, images_uploaded


# ─── Main ────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Importa productos a Odoo 18 (reanudable con checkpoint)"
    )
    parser.add_argument("--input",     default="export_data")
    parser.add_argument("--url",       required=True)
    parser.add_argument("--db",        required=True)
    parser.add_argument("--user",      required=True)
    parser.add_argument("--password",  required=True)
    parser.add_argument("--no-images", action="store_true")
    parser.add_argument("--no-skip",   action="store_true",
                        help="Crear aunque ya exista (cuidado: duplicados)")
    parser.add_argument("--dry-run",   action="store_true")
    parser.add_argument("--reset",     action="store_true",
                        help="Ignorar checkpoint y empezar de cero")
    args = parser.parse_args()

    input_dir  = Path(args.input)
    csv_file   = input_dir / "products.csv"
    cats_file  = input_dir / "categories.json"
    images_dir = input_dir / "images"
    ckpt_file  = input_dir / ".checkpoint_products.json"

    for f in [csv_file, cats_file]:
        if not f.exists():
            raise SystemExit(f"✗ No encontrado: {f}")

    print("=" * 60)
    print("  ODOO IMPORT PRODUCTOS → Odoo 18")
    if args.dry_run:
        print("  *** DRY-RUN ***")
    print("=" * 60)

    # Checkpoint
    checkpoint = Checkpoint(ckpt_file)
    if args.reset and ckpt_file.exists():
        ckpt_file.unlink()
        print("  ✓ Checkpoint eliminado — empezando de cero")
    if not args.dry_run:
        checkpoint.load()

    # Ctrl+C limpio
    def _sigint(sig, frame):
        print("\n\n  ⚠ Interrumpido — guardando checkpoint …")
        checkpoint.save()
        print(f"  ✓ Checkpoint guardado en {ckpt_file}")
        print("  Vuelve a correr el script para reanudar.")
        sys.exit(0)
    signal.signal(signal.SIGINT, _sigint)

    uid, models = connect(args.url, args.db, args.user, args.password)

    categories   = json.loads(cats_file.read_text(encoding="utf-8"))
    categ_id_map = import_categories(models, args.db, uid, args.password,
                                     categories, dry_run=args.dry_run)

    created, skipped, errors, error_log, images_up = import_products(
        models, args.db, uid, args.password,
        csv_file, categ_id_map, images_dir,
        checkpoint,
        skip_existing=not args.no_skip,
        include_images=not args.no_images,
        dry_run=args.dry_run,
    )

    log = {
        "imported_at":     datetime.now().isoformat(),
        "target_url":      args.url,
        "target_db":       args.db,
        "dry_run":         args.dry_run,
        "created":         created,
        "skipped":         skipped,
        "errors":          errors,
        "images_uploaded": images_up,
        "error_details":   error_log,
    }
    log_file = input_dir / "import_log.json"
    log_file.write_text(json.dumps(log, ensure_ascii=False, indent=2))

    print("\n" + "=" * 60)
    print("  IMPORTACIÓN COMPLETADA" + (" (DRY-RUN)" if args.dry_run else ""))
    print(f"  Creados    : {created}")
    print(f"  Omitidos   : {skipped}")
    print(f"  Errores    : {errors}")
    print(f"  Imágenes   : {images_up}")
    print(f"  Checkpoint : {ckpt_file}")
    print(f"  Log        : {log_file}")
    print("=" * 60)

    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
