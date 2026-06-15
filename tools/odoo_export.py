#!/usr/bin/env python3
"""
odoo_export.py — Exporta productos desde Odoo 12 a CSV + JSON + imágenes.

Uso:
    python3 odoo_export.py \
        --url    https://tu-servidor.com \
        --db     nombre_bd \
        --user   admin \
        --password tu_password \
        [--no-images]          # omitir descarga de imágenes
        [--output  export_data] # carpeta de salida

Salida:
    export_data/
        categories.json    — árbol de categorías
        products.csv       — todos los productos
        images/<id>.jpg    — imágenes (si no se usa --no-images)
        export_summary.json — resumen de la exportación
"""

import argparse
import base64
import csv
import json
import os
import sys
import time
import xmlrpc.client
from datetime import datetime
from pathlib import Path

# ─── Campos a exportar de product.template en Odoo 12 ───────────────────────

PRODUCT_FIELDS = [
    "id",
    "name",
    "default_code",       # referencia interna / SKU
    "barcode",
    "description",
    "description_sale",
    "description_purchase",
    "list_price",         # precio de venta
    "standard_price",     # costo
    "categ_id",           # categoría → (id, nombre)
    "type",               # consu | service | product
    "active",
    "sale_ok",
    "purchase_ok",
    "weight",
    "volume",
    "uom_id",             # unidad de medida → (id, nombre)
    "uom_po_id",          # unidad de compra → (id, nombre)
]

BATCH_SIZE = 100          # productos por request (ajustar si hay timeout)
IMAGE_BATCH = 20          # imágenes por request (son pesadas)


# ─── Conexión ────────────────────────────────────────────────────────────────

def connect(url, db, user, password):
    """Autentica contra Odoo y devuelve (uid, models_proxy)."""
    # Quitar barra final si la tiene
    url = url.rstrip("/")

    common = xmlrpc.client.ServerProxy(
        f"{url}/xmlrpc/2/common",
        allow_none=True,
    )

    print(f"  Conectando a {url} (BD: {db}) …")
    try:
        server_info = common.version()
        server_ver = server_info.get("server_version", "?")
        print(f"  Servidor Odoo versión: {server_ver}")
    except Exception as e:
        print(f"  ⚠  No se pudo leer la versión del servidor: {e}")

    uid = common.authenticate(db, user, password, {})
    if not uid:
        raise SystemExit(
            "✗ Autenticación fallida. "
            "Verifica URL, base de datos, usuario y contraseña."
        )

    print(f"  ✓ Autenticado como uid={uid}")
    models = xmlrpc.client.ServerProxy(
        f"{url}/xmlrpc/2/object",
        allow_none=True,
    )
    return uid, models


def rpc(models, db, uid, password, model, method, args, kwargs=None):
    """Wrapper para llamadas RPC con manejo de errores."""
    if kwargs is None:
        kwargs = {}
    try:
        return models.execute_kw(db, uid, password, model, method, args, kwargs)
    except xmlrpc.client.Fault as e:
        raise RuntimeError(f"RPC error ({model}.{method}): {e.faultString}") from e


# ─── Categorías ──────────────────────────────────────────────────────────────

def export_categories(models, db, uid, password):
    """Exporta todas las categorías de producto con su jerarquía."""
    print("\n[1/3] Exportando categorías …")

    cats = rpc(
        models, db, uid, password,
        "product.category", "search_read",
        [[]],
        {
            "fields": ["id", "name", "complete_name", "parent_id"],
            "order": "id asc",
        },
    )

    print(f"  ✓ {len(cats)} categorías encontradas")
    return cats


# ─── Productos ───────────────────────────────────────────────────────────────

def count_products(models, db, uid, password, include_archived=False):
    domain = [("active", "in", [True, False])] if include_archived else [("active", "=", True)]
    return rpc(
        models, db, uid, password,
        "product.template", "search_count",
        [domain],
    )


def export_products_batch(models, db, uid, password, offset, limit, include_archived=False):
    domain = [("active", "in", [True, False])] if include_archived else [("active", "=", True)]
    return rpc(
        models, db, uid, password,
        "product.template", "search_read",
        [domain],
        {
            "fields": PRODUCT_FIELDS,
            "offset": offset,
            "limit": limit,
            "order": "id asc",
        },
    )


def flatten_product(p):
    """Convierte el dict de Odoo (con many2one como listas) a dict plano."""
    return {
        "id":                    p.get("id"),
        "name":                  p.get("name", ""),
        "default_code":          p.get("default_code") or "",
        "barcode":               p.get("barcode") or "",
        "description":           (p.get("description") or "").replace("\n", "\\n"),
        "description_sale":      (p.get("description_sale") or "").replace("\n", "\\n"),
        "description_purchase":  (p.get("description_purchase") or "").replace("\n", "\\n"),
        "list_price":            p.get("list_price", 0.0),
        "standard_price":        p.get("standard_price", 0.0),
        "categ_id":              p["categ_id"][0] if p.get("categ_id") else "",
        "categ_name":            p["categ_id"][1] if p.get("categ_id") else "",
        "type":                  p.get("type", "consu"),
        "active":                p.get("active", True),
        "sale_ok":               p.get("sale_ok", True),
        "purchase_ok":           p.get("purchase_ok", True),
        "weight":                p.get("weight", 0.0),
        "volume":                p.get("volume", 0.0),
        "uom_id":                p["uom_id"][0] if p.get("uom_id") else "",
        "uom_name":              p["uom_id"][1] if p.get("uom_id") else "",
        "uom_po_id":             p["uom_po_id"][0] if p.get("uom_po_id") else "",
        "uom_po_name":           p["uom_po_id"][1] if p.get("uom_po_id") else "",
    }


# ─── Imágenes ─────────────────────────────────────────────────────────────────

def export_images(models, db, uid, password, product_ids, images_dir, resume=True):
    """Descarga imágenes de productos y las guarda como .jpg."""
    print(f"\n  Descargando imágenes ({len(product_ids)} productos) …")
    images_dir = Path(images_dir)
    images_dir.mkdir(parents=True, exist_ok=True)

    saved = 0
    skipped = 0
    missing = 0
    errors = 0

    for i in range(0, len(product_ids), IMAGE_BATCH):
        batch_ids = product_ids[i : i + IMAGE_BATCH]

        # Saltar si todas las imágenes del batch ya existen (resume)
        if resume:
            pending = [
                pid for pid in batch_ids
                if not (images_dir / f"{pid}.jpg").exists()
            ]
            if not pending:
                skipped += len(batch_ids)
                continue
            batch_ids = pending

        try:
            records = rpc(
                models, db, uid, password,
                "product.template", "read",
                [batch_ids],
                {"fields": ["id", "image"]},
            )
        except Exception as e:
            print(f"    ⚠ Error leyendo batch de imágenes (offset {i}): {e}")
            errors += len(batch_ids)
            continue

        for rec in records:
            img_b64 = rec.get("image")
            if not img_b64:
                missing += 1
                continue
            try:
                img_bytes = base64.b64decode(img_b64)
                out_path = images_dir / f"{rec['id']}.jpg"
                out_path.write_bytes(img_bytes)
                saved += 1
            except Exception as e:
                print(f"    ⚠ Error guardando imagen producto {rec['id']}: {e}")
                errors += 1

        # Progreso
        done = min(i + IMAGE_BATCH, len(product_ids))
        print(f"    {done}/{len(product_ids)} … guardadas={saved} sin_imagen={missing}", end="\r")
        time.sleep(0.05)  # no saturar el servidor

    print(
        f"\n  ✓ Imágenes: guardadas={saved}, "
        f"sin imagen={missing}, omitidas(cache)={skipped}, errores={errors}"
    )
    return saved


# ─── Main ────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Exporta productos de Odoo 12 a CSV + JSON + imágenes"
    )
    parser.add_argument("--url",       required=True,  help="URL del servidor Odoo (ej: https://mi-odoo.com)")
    parser.add_argument("--db",        required=True,  help="Nombre de la base de datos")
    parser.add_argument("--user",      required=True,  help="Usuario (ej: admin)")
    parser.add_argument("--password",  required=True,  help="Contraseña")
    parser.add_argument("--output",           default="export_data", help="Carpeta de salida (default: export_data)")
    parser.add_argument("--no-images",        action="store_true",   help="No descargar imágenes")
    parser.add_argument("--include-archived", action="store_true",   help="Incluir productos archivados (por defecto solo activos)")
    parser.add_argument("--limit",            type=int, default=0,   help="Limitar a N productos (0 = todos, útil para pruebas)")
    args = parser.parse_args()

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    images_dir = output_dir / "images"

    print("=" * 60)
    print("  ODOO EXPORT — Odoo 12 → CSV/JSON")
    print("=" * 60)

    # Conexión
    uid, models = connect(args.url, args.db, args.user, args.password)

    # 1. Categorías
    categories = export_categories(models, args.db, uid, args.password)
    cat_file = output_dir / "categories.json"
    cat_file.write_text(json.dumps(categories, ensure_ascii=False, indent=2))
    print(f"  → {cat_file}")

    # 2. Productos
    print("\n[2/3] Exportando productos …")
    if not args.include_archived:
        print("  (solo activos — usa --include-archived para incluir archivados)")
    total = count_products(models, args.db, uid, args.password, args.include_archived)
    if args.limit:
        total = min(total, args.limit)
    print(f"  Total a exportar: {total} productos")

    csv_file = output_dir / "products.csv"
    all_product_ids = []
    rows_written = 0

    with open(csv_file, "w", newline="", encoding="utf-8") as f:
        writer = None

        for offset in range(0, total, BATCH_SIZE):
            limit = min(BATCH_SIZE, total - offset)
            batch = export_products_batch(
                models, args.db, uid, args.password, offset, limit, args.include_archived
            )

            for p in batch:
                row = flatten_product(p)
                if writer is None:
                    writer = csv.DictWriter(f, fieldnames=list(row.keys()))
                    writer.writeheader()
                writer.writerow(row)
                all_product_ids.append(p["id"])
                rows_written += 1

            pct = round(rows_written / total * 100)
            print(f"  {rows_written}/{total} ({pct}%) …", end="\r")
            time.sleep(0.02)

    print(f"\n  ✓ {rows_written} productos exportados → {csv_file}")

    # 3. Imágenes
    if not args.no_images:
        print("\n[3/3] Descargando imágenes …")
        images_saved = export_images(
            models, args.db, uid, args.password,
            all_product_ids, images_dir,
        )
    else:
        print("\n[3/3] Imágenes omitidas (--no-images)")
        images_saved = 0

    # Resumen
    summary = {
        "exported_at":    datetime.now().isoformat(),
        "source_url":     args.url,
        "source_db":      args.db,
        "categories":     len(categories),
        "products":       rows_written,
        "images_saved":   images_saved,
        "output_dir":     str(output_dir.resolve()),
    }
    summary_file = output_dir / "export_summary.json"
    summary_file.write_text(json.dumps(summary, ensure_ascii=False, indent=2))

    print("\n" + "=" * 60)
    print("  EXPORTACIÓN COMPLETADA")
    print(f"  Categorías : {len(categories)}")
    print(f"  Productos  : {rows_written}")
    print(f"  Imágenes   : {images_saved}")
    print(f"  Carpeta    : {output_dir.resolve()}")
    print("=" * 60)
    print(f"\nSiguiente paso:")
    print(f"  python3 odoo_import.py --input {output_dir} \\")
    print(f"      --url http://localhost:8069 --db america \\")
    print(f"      --user admin --password admin")


if __name__ == "__main__":
    main()
