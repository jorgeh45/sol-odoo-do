# Herramientas de Migración — Odoo 12 → Odoo 18

Scripts Python para exportar productos de Odoo 12 e importarlos a Odoo 18.
Usan la **API XML-RPC nativa** de Odoo — no requieren módulos adicionales en ninguno de los dos servidores.

---

## Requisitos

Solo Python 3 estándar (no requiere `pip install` de nada — solo librerías incluidas en Python):
- `xmlrpc.client` (stdlib)
- `csv`, `json`, `base64`, `pathlib` (stdlib)

---

## Paso 1 — Exportar desde Odoo 12

```bash
cd tools/

python3 odoo_export.py \
    --url      https://tu-servidor-odoo12.com \
    --db       nombre_bd \
    --user     admin \
    --password tu_password
```

### Opciones del export

| Flag | Descripción |
|---|---|
| `--no-images` | No descargar imágenes (más rápido, ~15k productos sin imágenes tarda ~5 min) |
| `--limit 100` | Solo exportar 100 productos (útil para probar) |
| `--output mi_carpeta` | Carpeta de salida (default: `export_data/`) |

### Salida

```
export_data/
  categories.json       — árbol de categorías de producto
  products.csv          — todos los productos (una fila por producto)
  images/
    123.jpg             — imagen del producto con id=123
    456.jpg             — etc.
  export_summary.json   — resumen: cuántos productos/categorías/imágenes
```

---

## Paso 2 — Importar a Odoo 18

```bash
python3 odoo_import.py \
    --input    export_data \
    --url      http://localhost:8069 \
    --db       america \
    --user     admin \
    --password admin
```

### Opciones del import

| Flag | Descripción |
|---|---|
| `--no-images` | No subir imágenes |
| `--dry-run` | Simular sin escribir nada (verificar que todo se leería bien) |
| `--no-skip` | Crear productos aunque ya existan (puede generar duplicados) |

### Comportamiento por defecto

- **Idempotente**: si se interrumpe, se puede volver a correr. Los productos ya creados se omiten (identificados por `default_code`; si está vacío, por `name`).
- **Categorías**: se crean automáticamente respetando la jerarquía. Si ya existen en Odoo 18, se reutilizan.
- **Tipos de producto**: `consu` → consumible, `service` → servicio, `product` → almacenable.
- **Imágenes**: se suben como `image_1920` (campo correcto en Odoo 13+).

### Salida

```
export_data/
  import_log.json   — cuántos creados/omitidos/errores, detalle de errores
```

---

## Ejemplo — Prueba rápida (solo 10 productos, sin imágenes)

```bash
# Exportar 10 productos sin imágenes
python3 odoo_export.py \
    --url https://tu-odoo12.com --db tu_bd \
    --user admin --password admin \
    --no-images --limit 10

# Simular import (dry-run)
python3 odoo_import.py \
    --url http://localhost:8069 --db america \
    --user admin --password admin \
    --no-images --dry-run

# Import real
python3 odoo_import.py \
    --url http://localhost:8069 --db america \
    --user admin --password admin \
    --no-images
```

---

## Campos que se migran

| Campo Odoo 12 | Campo Odoo 18 | Descripción |
|---|---|---|
| `name` | `name` | Nombre del producto |
| `default_code` | `default_code` | Referencia interna / SKU |
| `barcode` | `barcode` | Código de barras |
| `description` | `description` | Descripción interna |
| `description_sale` | `description_sale` | Descripción de ventas |
| `description_purchase` | `description_purchase` | Descripción de compras |
| `list_price` | `list_price` | Precio de venta |
| `standard_price` | `standard_price` | Costo |
| `categ_id` | `categ_id` | Categoría (se crea si no existe) |
| `type` | `detailed_type` | Tipo (consu/service/product) |
| `active` | `active` | Activo/archivado |
| `sale_ok` | `sale_ok` | Se puede vender |
| `purchase_ok` | `purchase_ok` | Se puede comprar |
| `weight` | `weight` | Peso |
| `volume` | `volume` | Volumen |
| `image` | `image_1920` | Imagen principal |
