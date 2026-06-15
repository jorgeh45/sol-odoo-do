#!/usr/bin/env python3
"""
odoo_export_customers.py — Exporta clientes/contactos desde Odoo 12.

Uso:
    python3 odoo_export_customers.py \
        --url    https://tu-servidor.com \
        --db     nombre_bd \
        --user   admin \
        --password tu_password \
        [--no-images]
        [--output export_data_customers]
"""

import argparse
import base64
import csv
import json
import time
import xmlrpc.client
from datetime import datetime
from pathlib import Path

PARTNER_FIELDS = [
    "id",
    "name",
    "ref",                # referencia interna
    "email",
    "phone",
    "mobile",
    "street",
    "street2",
    "city",
    "state_id",           # → (id, nombre)
    "zip",
    "country_id",         # → (id, nombre)
    "vat",                # RNC / Cédula
    "website",
    "comment",            # notas internas
    "customer",           # bool en Odoo 12
    "supplier",           # bool en Odoo 12
    "active",
    "is_company",
    "company_type",       # 'company' | 'person'
    "parent_id",          # empresa madre de un contacto
    "lang",
]

BATCH_SIZE  = 100
IMAGE_BATCH = 20


def connect(url, db, user, password):
    url = url.rstrip("/")
    common = xmlrpc.client.ServerProxy(f"{url}/xmlrpc/2/common", allow_none=True)
    print(f"  Conectando a {url} …")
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


def rpc(models, db, uid, pw, model, method, args, kwargs=None, retries=4):
    """RPC con reintentos automáticos en errores transitorios (502, timeout)."""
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


def flatten_partner(p):
    return {
        "id":           p.get("id"),
        "name":         p.get("name", ""),
        "ref":          p.get("ref") or "",
        "email":        p.get("email") or "",
        "phone":        p.get("phone") or "",
        "mobile":       p.get("mobile") or "",
        "street":       p.get("street") or "",
        "street2":      p.get("street2") or "",
        "city":         p.get("city") or "",
        "state_id":     p["state_id"][0] if p.get("state_id") else "",
        "state_name":   p["state_id"][1] if p.get("state_id") else "",
        "zip":          p.get("zip") or "",
        "country_id":   p["country_id"][0] if p.get("country_id") else "",
        "country_name": p["country_id"][1] if p.get("country_id") else "",
        "vat":          p.get("vat") or "",
        "website":      p.get("website") or "",
        "comment":      (p.get("comment") or "").replace("\n", "\\n"),
        "customer":     p.get("customer", False),
        "supplier":     p.get("supplier", False),
        "active":       p.get("active", True),
        "is_company":   p.get("is_company", False),
        "company_type": p.get("company_type", "person"),
        "parent_id":    p["parent_id"][0] if p.get("parent_id") else "",
        "parent_name":  p["parent_id"][1] if p.get("parent_id") else "",
        "lang":         p.get("lang") or "",
    }


def export_images(models, db, uid, pw, ids, images_dir, resume=True):
    images_dir = Path(images_dir)
    images_dir.mkdir(parents=True, exist_ok=True)
    saved = skipped = missing = errors = 0

    for i in range(0, len(ids), IMAGE_BATCH):
        batch = ids[i: i + IMAGE_BATCH]
        if resume:
            pending = [x for x in batch if not (images_dir / f"{x}.jpg").exists()]
            if not pending:
                skipped += len(batch)
                continue
            batch = pending
        try:
            recs = rpc(models, db, uid, pw, "res.partner", "read",
                       [batch], {"fields": ["id", "image"]})
        except Exception as e:
            print(f"    ⚠ Error batch imágenes offset {i}: {e}")
            errors += len(batch)
            continue
        for r in recs:
            img = r.get("image")
            if not img:
                missing += 1
                continue
            try:
                (images_dir / f"{r['id']}.jpg").write_bytes(base64.b64decode(img))
                saved += 1
            except Exception:
                errors += 1
        print(f"    {min(i+IMAGE_BATCH, len(ids))}/{len(ids)} guardadas={saved}", end="\r")
        time.sleep(0.05)

    print(f"\n  ✓ Imágenes clientes: guardadas={saved}, sin imagen={missing}, omitidas={skipped}, errores={errors}")
    return saved


def main():
    ap = argparse.ArgumentParser(description="Exporta clientes de Odoo 12")
    ap.add_argument("--url",       required=True)
    ap.add_argument("--db",        required=True)
    ap.add_argument("--user",      required=True)
    ap.add_argument("--password",  required=True)
    ap.add_argument("--output",    default="export_data_customers")
    ap.add_argument("--no-images", action="store_true")
    ap.add_argument("--limit",     type=int, default=0)
    args = ap.parse_args()

    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)

    print("=" * 60)
    print("  ODOO EXPORT CLIENTES — Odoo 12 → CSV")
    print("=" * 60)

    uid, models = connect(args.url, args.db, args.user, args.password)

    # Solo clientes o proveedores (excluir archivados del sistema)
    domain = [
        "|",
        ("customer", "=", True),
        ("supplier", "=", True),
        ("active", "in", [True, False]),
    ]

    print("\n[1/2] Contando contactos …")
    total = rpc(models, args.db, uid, args.password,
                "res.partner", "search_count", [domain])
    if args.limit:
        total = min(total, args.limit)
    print(f"  Total: {total} contactos")

    csv_file = out / "customers.csv"
    all_ids = []
    written = 0

    # Reanudar si el CSV ya existe y tiene filas
    resume_offset = 0
    if csv_file.exists():
        with open(csv_file, encoding="utf-8") as f:
            existing = list(csv.DictReader(f))
        if existing:
            resume_offset = len(existing)
            written = resume_offset
            all_ids = [int(r["id"]) for r in existing]
            print(f"  ↩ Reanudando desde offset {resume_offset} ({written} ya exportados)")

    print(f"\n[2/2] Exportando … (inicio offset={resume_offset})")
    open_mode = "a" if resume_offset > 0 else "w"
    with open(csv_file, open_mode, newline="", encoding="utf-8") as f:
        writer = None
        if resume_offset == 0:
            pass  # header se escribe al primer registro
        for offset in range(resume_offset, total, BATCH_SIZE):
            limit = min(BATCH_SIZE, total - offset)
            batch = rpc(models, args.db, uid, args.password,
                        "res.partner", "search_read",
                        [domain],
                        {"fields": PARTNER_FIELDS, "offset": offset,
                         "limit": limit, "order": "id asc"})
            for p in batch:
                row = flatten_partner(p)
                if writer is None:
                    writer = csv.DictWriter(f, fieldnames=list(row.keys()))
                    if resume_offset == 0:
                        writer.writeheader()
                writer.writerow(row)
                all_ids.append(p["id"])
                written += 1
            pct = round(written / total * 100)
            print(f"  {written}/{total} ({pct}%) …", end="\r")
            time.sleep(0.02)

    print(f"\n  ✓ {written} contactos → {csv_file}")

    images_saved = 0
    if not args.no_images:
        print("\n[+] Descargando imágenes de clientes …")
        images_saved = export_images(models, args.db, uid, args.password,
                                     all_ids, out / "images")
    else:
        print("\n[+] Imágenes omitidas (--no-images)")

    summary = {
        "exported_at": datetime.now().isoformat(),
        "source_url":  args.url,
        "source_db":   args.db,
        "customers":   written,
        "images":      images_saved,
    }
    (out / "export_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2))

    print("\n" + "=" * 60)
    print(f"  Contactos exportados : {written}")
    print(f"  Imágenes             : {images_saved}")
    print(f"  Carpeta              : {out.resolve()}")
    print("=" * 60)


if __name__ == "__main__":
    main()
