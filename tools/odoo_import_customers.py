#!/usr/bin/env python3
"""
odoo_import_customers.py — Importa clientes/contactos a Odoo 18 (reanudable).

Características:
  - Checkpoint automático cada 200 registros → reanudar con Ctrl+C o crash
  - Ctrl+C limpio: guarda checkpoint antes de salir
  - Deduplicación por VAT → email → name (en ese orden)
  - Idempotente: se puede correr múltiples veces sin duplicar datos

Uso:
    python3 odoo_import_customers.py \\
        --input    export_data_customers \\
        --url      http://localhost:8069 \\
        --db       america \\
        --user     admin \\
        --password admin \\
        [--no-images] [--dry-run] [--reset]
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

CHECKPOINT_EVERY = 200


# ─── Checkpoint ──────────────────────────────────────────────────────────────

class Checkpoint:
    def __init__(self, path: Path):
        self.path = path
        self.processed_ids: set  = set()
        self.old_to_new_id: dict = {}
        self.images_done: set    = set()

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

    def mark(self, old_id: int, new_id=None):
        self.processed_ids.add(old_id)
        if new_id is not None:
            self.old_to_new_id[old_id] = new_id

    def mark_image(self, old_id: int):
        self.images_done.add(old_id)

    def is_done(self, old_id: int) -> bool:
        return old_id in self.processed_ids

    def image_done(self, old_id: int) -> bool:
        return old_id in self.images_done


# ─── Conexión ────────────────────────────────────────────────────────────────

def connect(url, db, user, password):
    url = url.rstrip("/")
    common = xmlrpc.client.ServerProxy(f"{url}/xmlrpc/2/common", allow_none=True)
    print(f"  Conectando a {url} …")
    try:
        info = common.version()
        print(f"  Odoo {info.get('server_version','?')}")
    except Exception:
        pass
    uid = common.authenticate(db, user, password, {})
    if not uid:
        raise SystemExit("✗ Autenticación fallida.")
    print(f"  ✓ uid={uid}")
    return uid, xmlrpc.client.ServerProxy(f"{url}/xmlrpc/2/object", allow_none=True)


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


# ─── Índices de deduplicación ────────────────────────────────────────────────

def load_existing(models, db, uid, pw):
    print("  Cargando contactos existentes en Odoo 18 …")
    recs = rpc(models, db, uid, pw,
               "res.partner", "search_read",
               [[("active", "in", [True, False])]],
               {"fields": ["id", "vat", "email", "name"]})
    by_vat   = {}
    by_email = {}
    by_name  = {}
    for r in recs:
        vat = (r.get("vat")   or "").strip().upper()
        em  = (r.get("email") or "").strip().lower()
        nm  = (r.get("name")  or "").strip().lower()
        if vat: by_vat[vat]   = r["id"]
        if em:  by_email[em]  = r["id"]
        if nm:  by_name[nm]   = r["id"]
    print(f"  → {len(recs)} contactos en Odoo 18")
    return by_vat, by_email, by_name


def is_duplicate(row, by_vat, by_email, by_name):
    vat = (row.get("vat")   or "").strip().upper()
    em  = (row.get("email") or "").strip().lower()
    nm  = (row.get("name")  or "").strip().lower()
    if vat and vat in by_vat:   return True, f"vat={vat}"
    if em  and em  in by_email: return True, f"email={em}"
    if nm  and nm  in by_name:  return True, f"name={nm}"
    return False, ""


# ─── Catálogos de países ─────────────────────────────────────────────────────

def get_country_cache(models, db, uid, pw):
    countries = rpc(models, db, uid, pw, "res.country", "search_read",
                    [[]], {"fields": ["id", "name", "code"]})
    by_name = {c["name"].lower(): c["id"] for c in countries}
    by_code = {c["code"].upper(): c["id"] for c in countries}
    states  = rpc(models, db, uid, pw, "res.country.state", "search_read",
                  [[]], {"fields": ["id", "name"]})
    states_by_name = {s["name"].lower(): s["id"] for s in states}
    return by_name, by_code, states_by_name


# ─── Valores del partner ─────────────────────────────────────────────────────

def build_vals(row, old_to_new_id, country_by_name, country_by_code, state_by_name):
    def opt(v):
        s = str(v).strip() if v else ""
        return s or False

    def optbool(v):
        if isinstance(v, bool): return v
        return str(v).lower() in ("true", "1", "yes")

    vals = {
        "name":       row["name"].strip(),
        "is_company": optbool(row.get("is_company", False)),
        "active":     optbool(row.get("active", True)),
    }
    if optbool(row.get("customer", False)): vals["customer_rank"] = 1
    if optbool(row.get("supplier", False)): vals["supplier_rank"] = 1

    for field in ("ref", "email", "phone", "mobile",
                  "street", "street2", "city", "zip", "vat", "website"):
        v = opt(row.get(field))
        if v: vals[field] = v

    if opt(row.get("comment")):
        vals["comment"] = row["comment"].replace("\\n", "\n")
    if opt(row.get("lang")):
        vals["lang"] = row["lang"]

    # País y estado
    cname = (row.get("country_name") or "").strip()
    if cname:
        cid = country_by_name.get(cname.lower()) or country_by_code.get(cname.upper())
        if cid: vals["country_id"] = cid

    sname = (row.get("state_name") or "").strip()
    if sname:
        sid = state_by_name.get(sname.lower())
        if sid: vals["state_id"] = sid

    # Empresa madre (solo si ya fue creada en esta sesión)
    old_parent = row.get("parent_id")
    if old_parent:
        try:
            new_parent = old_to_new_id.get(int(old_parent))
            if new_parent: vals["parent_id"] = new_parent
        except (ValueError, TypeError):
            pass

    return vals


def eta_str(done, total, start_ts):
    elapsed = time.time() - start_ts
    if done == 0: return "--:--"
    rate = done / elapsed
    remaining = (total - done) / rate
    return str(timedelta(seconds=int(remaining)))


# ─── Import principal ────────────────────────────────────────────────────────

def import_partners(models, db, uid, pw, csv_file, images_dir,
                    checkpoint, include_images=True, dry_run=False):

    by_vat, by_email, by_name_idx = load_existing(models, db, uid, pw)
    print("  Cargando catálogo de países …")
    country_by_name, country_by_code, state_by_name = get_country_cache(models, db, uid, pw)

    with open(csv_file, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    total = len(rows)

    already_done = len(checkpoint.processed_ids)
    pending      = total - already_done
    print(f"  Total CSV: {total} | Ya procesados: {already_done} | Pendientes: {pending}")

    # Empresas primero (para que los contactos puedan resolver parent_id)
    companies = [r for r in rows
                 if str(r.get("is_company","")).lower() in ("true","1") or not r.get("parent_id")]
    contacts  = [r for r in rows if r not in companies]
    ordered   = companies + contacts

    created = skipped = errors = 0
    error_log = []
    start_ts = time.time()

    for i, row in enumerate(ordered):
        name   = row.get("name", "").strip()
        old_id = int(row.get("id", 0)) if row.get("id") else 0

        # Reanudar
        if checkpoint.is_done(old_id):
            skipped += 1
            continue

        if not name:
            errors += 1
            error_log.append({"old_id": old_id, "reason": "nombre vacío"})
            checkpoint.mark(old_id)
            continue

        # Deduplicar
        dup, _ = is_duplicate(row, by_vat, by_email, by_name_idx)
        if dup:
            skipped += 1
            checkpoint.mark(old_id)
            continue

        vals = build_vals(row, checkpoint.old_to_new_id,
                          country_by_name, country_by_code, state_by_name)

        if dry_run:
            created += 1
            checkpoint.mark(old_id, -(created))
        else:
            try:
                new_id = rpc(models, db, uid, pw, "res.partner", "create", [vals])
                created += 1
                checkpoint.mark(old_id, new_id)
                # Actualizar índices
                vat = (row.get("vat")   or "").strip().upper()
                em  = (row.get("email") or "").strip().lower()
                if vat: by_vat[vat]          = new_id
                if em:  by_email[em]         = new_id
                by_name_idx[name.lower()]    = new_id
            except Exception as e:
                errors += 1
                error_log.append({"old_id": old_id, "name": name, "reason": str(e)})
                checkpoint.mark(old_id)

        done_now = created + errors
        if done_now > 0 and done_now % CHECKPOINT_EVERY == 0 and not dry_run:
            checkpoint.save()

        done = i + 1
        if done % 100 == 0 or done == total:
            eta = eta_str(done - already_done, pending, start_ts) if pending else "0:00:00"
            print(f"  {done}/{total} — ✓{created} ⊘{skipped} ✗{errors}  ETA {eta}   ", end="\r")

    if not dry_run:
        checkpoint.save()

    print(f"\n  ✓ Contactos: creados={created}, omitidos={skipped}, errores={errors}")

    # Imágenes
    images_up = 0
    if include_images and not dry_run:
        print("\n[+] Subiendo imágenes de clientes …")
        images_dir = Path(images_dir)
        items = [(oid, nid) for oid, nid in checkpoint.old_to_new_id.items()
                 if not checkpoint.image_done(oid) and nid > 0]
        total_img = len(items)
        print(f"  Pendientes: {total_img} imágenes")
        uploaded = missing = img_errors = 0

        for j, (old_id, new_id) in enumerate(items):
            img_path = images_dir / f"{old_id}.jpg"
            if not img_path.exists():
                missing += 1
                checkpoint.mark_image(old_id)
                continue
            try:
                img_b64 = base64.b64encode(img_path.read_bytes()).decode()
                rpc(models, db, uid, pw, "res.partner", "write",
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
        images_up = uploaded
    elif not include_images:
        print("\n[+] Imágenes omitidas (--no-images)")

    return created, skipped, errors, error_log, images_up


# ─── Main ────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(
        description="Importa clientes a Odoo 18 (reanudable con checkpoint)"
    )
    ap.add_argument("--input",     default="export_data_customers")
    ap.add_argument("--url",       required=True)
    ap.add_argument("--db",        required=True)
    ap.add_argument("--user",      required=True)
    ap.add_argument("--password",  required=True)
    ap.add_argument("--no-images", action="store_true")
    ap.add_argument("--dry-run",   action="store_true")
    ap.add_argument("--reset",     action="store_true",
                    help="Ignorar checkpoint y empezar de cero")
    args = ap.parse_args()

    input_dir  = Path(args.input)
    csv_file   = input_dir / "customers.csv"
    images_dir = input_dir / "images"
    ckpt_file  = input_dir / ".checkpoint_customers.json"

    if not csv_file.exists():
        raise SystemExit(f"✗ No encontrado: {csv_file}")

    print("=" * 60)
    print("  ODOO IMPORT CLIENTES → Odoo 18")
    if args.dry_run: print("  *** DRY-RUN ***")
    print("=" * 60)

    checkpoint = Checkpoint(ckpt_file)
    if args.reset and ckpt_file.exists():
        ckpt_file.unlink()
        print("  ✓ Checkpoint eliminado — empezando de cero")
    if not args.dry_run:
        checkpoint.load()

    def _sigint(sig, frame):
        print("\n\n  ⚠ Interrumpido — guardando checkpoint …")
        checkpoint.save()
        print(f"  ✓ Checkpoint guardado en {ckpt_file}")
        print("  Vuelve a correr el script para reanudar.")
        sys.exit(0)
    signal.signal(signal.SIGINT, _sigint)

    uid, models = connect(args.url, args.db, args.user, args.password)

    created, skipped, errors, error_log, images_up = import_partners(
        models, args.db, uid, args.password,
        csv_file, images_dir, checkpoint,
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

    if errors: sys.exit(1)


if __name__ == "__main__":
    main()
