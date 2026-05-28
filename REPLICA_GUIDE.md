# Guía de Replicación — Odoo 18 Community · Localización Dominicana

> Versión del entorno: Odoo 18.0-20260513  
> BD: `america` · Puerto: `8069`  
> Preparada para ser seguida por otro agente de IA o desarrollador.  
> **No incluye data de prueba.** La configuración inicial de Odoo (empresa, diarios, comprobantes) se hace manualmente al final.

---

## 1. Prerrequisitos

- Docker Desktop ≥ 4.x con Docker Compose v2
- Git
- 4 GB RAM disponibles para los contenedores
- Puertos libres: `8069` (Odoo), `5432` (PostgreSQL), `8080` (API DGII)

---

## 2. Estructura de directorios

```
Sol/
├── docker-compose.yml
├── .env
├── Dockerfile
├── config/
│   └── odoo.conf
├── services/
│   └── dgii-api/
│       ├── Dockerfile
│       ├── main.py
│       └── requirements.txt
├── addons/
│   ├── custom/          ← git: github.com/jorgeh45/custom_sol (branch main)
│   ├── l10n-dominicana/ ← git: github.com/jorgeh45/l10n-dominicana (branch 18.0)
│   ├── oca-web/         ← git: github.com/OCA/web sparse (branch 18.0)
│   ├── oca-server-tools/← git: github.com/OCA/server-tools sparse (branch 18.0)
│   └── muk-web/         ← git: github.com/muk-it/odoo-modules sparse (branch 18.0) + PATCHES
├── pgdata/              ← volumen PostgreSQL (ignorado en git)
└── MODULOS.md
```

---

## 3. Archivos de infraestructura

### 3.1 `docker-compose.yml`

```yaml
services:

  db:
    image: postgres:16
    container_name: odoo18_do_db
    environment:
      POSTGRES_DB: ${POSTGRES_DB}
      POSTGRES_USER: ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
    volumes:
      - ./pgdata:/var/lib/postgresql/data
    ports:
      - "5432:5432"
    restart: unless-stopped
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U ${POSTGRES_USER}"]
      interval: 10s
      timeout: 5s
      retries: 5

  dgii-api:
    build: ./services/dgii-api
    container_name: odoo18_dgii_api
    environment:
      DGII_RNC_URL: ${DGII_RNC_URL:-https://dgii.gov.do/app/WebApps/Consultas/RNC/DGII_RNC.zip}
      DB_PATH: /data/dgii_rnc.db
      DOWNLOAD_TIMEOUT: "120"
      SEARCH_LIMIT: "20"
    volumes:
      - dgii_data:/data
    ports:
      - "8080:8080"
    restart: unless-stopped
    healthcheck:
      test: ["CMD-SHELL", "curl -sf http://localhost:8080/health || exit 1"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 10s

  odoo:
    build: .
    container_name: odoo18_do_web
    depends_on:
      db:
        condition: service_healthy
      dgii-api:
        condition: service_started
    environment:
      HOST: db
      PORT: 5432
      USER: odoo
      PASSWORD: ${POSTGRES_PASSWORD}
      DGII_API_URL: http://dgii-api:8080/api
    volumes:
      - odoo_data:/var/lib/odoo
      - ./config/odoo.conf:/etc/odoo/odoo.conf:ro
      - ./addons:/mnt/extra-addons
    ports:
      - "8069:8069"
    restart: unless-stopped

volumes:
  odoo_data:
  dgii_data:
```

### 3.2 `.env`

```env
POSTGRES_DB=postgres
POSTGRES_USER=odoo
POSTGRES_PASSWORD=odoo_secret_2024
```

### 3.3 `Dockerfile` (raíz del proyecto)

```dockerfile
FROM odoo:18.0

USER root
RUN pip3 install --no-cache-dir stdnum

USER odoo
```

> **Nota:** `python-stdnum` es requerido por `l10n_do_accounting` para validación de RNC/Cédula.

### 3.4 `config/odoo.conf`

```ini
[options]
addons_path = /usr/lib/python3/dist-packages/odoo/addons,/mnt/extra-addons/l10n-dominicana,/mnt/extra-addons/custom,/mnt/extra-addons/oca-web,/mnt/extra-addons/oca-server-tools,/mnt/extra-addons/muk-web

data_dir = /var/lib/odoo

db_host = db
db_port = 5432
db_user = odoo
db_password = odoo_secret_2024
dbfilter = .*

http_port = 8069
workers = 0

log_level = info
log_handler = :INFO

; Cambiar en producción
admin_passwd = admin_master_2024
```

### 3.5 `services/dgii-api/requirements.txt`

```
fastapi==0.111.0
uvicorn[standard]==0.29.0
requests==2.32.2
```

### 3.6 `services/dgii-api/Dockerfile`

```dockerfile
FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY main.py .
RUN mkdir -p /data
EXPOSE 8080
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
```

El archivo `main.py` de la API DGII es un microservicio FastAPI que descarga `DGII_RNC.zip` de la DGII, lo carga en SQLite y expone endpoints REST compatibles con `l10n_do_dgii_rnc`. Ver el código en el repo.

---

## 4. Clonar repositorios de addons

Ejecutar desde la raíz del proyecto (`Sol/`):

```bash
# 4.1 Localización dominicana (fork personal de yasmanycastillo/l10n-dominicana)
git clone -b 18.0 https://github.com/jorgeh45/l10n-dominicana.git addons/l10n-dominicana

# 4.2 Módulos custom (stub currency_rate_live, dgii_rnc_local, partner_statement,
#     pos_online_payment_fix, base_sparse_field)
git clone https://github.com/jorgeh45/custom_sol.git addons/custom

# 4.3 OCA/web — sparse checkout (solo los módulos necesarios)
mkdir -p addons/oca-web
git -C addons/oca-web init
git -C addons/oca-web remote add origin https://github.com/OCA/web.git
git -C addons/oca-web sparse-checkout init --cone
git -C addons/oca-web sparse-checkout set web_responsive web_theme_classic web_company_color web_dark_mode web_environment_ribbon
git -C addons/oca-web fetch --depth=1 origin 18.0
git -C addons/oca-web checkout 18.0

# 4.4 OCA/server-tools — sparse checkout (solo base_sparse_field_list_support)
mkdir -p addons/oca-server-tools
git -C addons/oca-server-tools init
git -C addons/oca-server-tools remote add origin https://github.com/OCA/server-tools.git
git -C addons/oca-server-tools sparse-checkout init --cone
git -C addons/oca-server-tools sparse-checkout set base_sparse_field_list_support
git -C addons/oca-server-tools fetch --depth=1 origin 18.0
git -C addons/oca-server-tools checkout 18.0

# 4.5 muk-it/odoo-modules — sparse checkout (tema backend MuK)
mkdir -p addons/muk-web
git -C addons/muk-web init
git -C addons/muk-web remote add origin https://github.com/muk-it/odoo-modules.git
git -C addons/muk-web sparse-checkout init --cone
git -C addons/muk-web sparse-checkout set muk_web_theme muk_web_colors muk_web_chatter muk_web_dialog muk_web_appsbar
git -C addons/muk-web fetch --depth=1 origin 18.0
git -C addons/muk-web checkout 18.0
```

---

## 5. Parches obligatorios a muk_web_theme

> **⚠️ Crítico.** Sin estos parches Odoo muestra pantalla blanca o el menú de apps se abre y cierra instantáneamente. Causa: incompatibilidad entre `muk_web_theme` y `web_responsive` en Odoo 18.0-20260513.

### Parche 1 — `addons/muk-web/muk_web_theme/static/src/webclient/navbar/navbar.xml`

Reemplazar el contenido completo del archivo con:

```xml
<?xml version="1.0" encoding="UTF-8" ?>
<!--
    PATCH: Odoo 18.0-20260513 + web_responsive compatibility fix.
    web_responsive already replaces //Dropdown in web.NavBar.AppsMenu with its
    own AppsMenu grid component. If muk_web_theme tries to also replace //Dropdown
    the element no longer exists → OWL crash / white screen.
    The muk_web_appsbar sidebar already provides full app navigation, so this
    navbar override is disabled.
-->
<templates xml:space="preserve">
</templates>
```

### Parche 2 — `addons/muk-web/muk_web_theme/static/src/webclient/navbar/navbar.js`

Reemplazar el contenido completo del archivo con:

```javascript
import { patch } from '@web/core/utils/patch';
import { useService } from '@web/core/utils/hooks';

import { NavBar } from '@web/webclient/navbar/navbar';

// PATCH: web_responsive already registers its own AppsMenu (a plain Component)
// to NavBar.components. If muk_web_theme registers its AppsMenu (a Dropdown
// subclass with ACTION_MANAGER:UI-UPDATED → close), it overrides web_responsive
// and causes the apps grid to open and immediately close.
// Since navbar.xml is disabled for compatibility with web_responsive, we also
// skip the AppsMenu component override here.

patch(NavBar.prototype, {
	setup() {
        super.setup();
        this.appMenuService = useService('app_menu');
    },
});
```

---

## 6. Primer arranque

```bash
# Construir imágenes y levantar todo
docker compose up -d --build

# Verificar que los 3 servicios estén healthy
docker compose ps

# Ver logs de Odoo (esperar "HTTP service running on")
docker logs -f odoo18_do_web
```

---

## 7. Crear la base de datos

Abrir `http://localhost:8069` en el navegador.

Completar el formulario:
- **Master Password:** `admin_master_2024`
- **Database Name:** `america`
- **Email:** `admin@example.com`
- **Password:** `admin` (cambiar después)
- **Language:** Español (República Dominicana)
- **Country:** Dominican Republic
- **Demo data:** ❌ NO marcar

Clic en **Create Database**.

---

## 8. Instalación de módulos

Una vez creada la BD, ejecutar desde la terminal:

```bash
# 8.1 Instalar localización dominicana base
docker compose run --rm odoo odoo \
  --config=/etc/odoo/odoo.conf -d america \
  --init=l10n_do,l10n_do_accounting,l10n_do_dgii_rnc,l10n_do_fiscal_reports,l10n_do_currency_rate_live,l10n_do_pos \
  --stop-after-init

# 8.2 Instalar módulos custom
docker compose run --rm odoo odoo \
  --config=/etc/odoo/odoo.conf -d america \
  --init=currency_rate_live,l10n_do_dgii_rnc_local,l10n_do_partner_statement,pos_online_payment_fix,base_sparse_field \
  --stop-after-init

# 8.3 Instalar módulos de tema
docker compose run --rm odoo odoo \
  --config=/etc/odoo/odoo.conf -d america \
  --init=web_responsive,web_dark_mode,web_environment_ribbon,muk_web_chatter,muk_web_dialog,muk_web_appsbar,muk_web_colors,muk_web_theme \
  --stop-after-init

# 8.4 Levantar Odoo
docker compose up -d odoo
```

> **Nota:** `web_company_color` NO se instala — tiene un bug de compatibilidad con Odoo 18 donde sirve SCSS dinámico en ruta `/static/` que devuelve 404, rompiendo el bundle de assets y causando pantalla blanca.

---

## 9. Configuración manual en Odoo UI

### 9.1 Datos de la empresa

`Ajustes → Empresas → tu empresa`

| Campo | Valor |
|---|---|
| Nombre | (nombre real de la empresa) |
| RNC | (RNC de la empresa, 9 dígitos) |
| Dirección | (dirección completa) |
| Teléfono | (teléfono con formato 809-000-0000) |
| País | República Dominicana |
| Moneda | DOP — Peso Dominicano |

### 9.2 Cargar el plan de cuentas dominicano

Esto activa los diarios, cuentas contables y la configuración fiscal.

`Ajustes → Técnico → Secuencias e identificadores` → NO, en su lugar usar la consola:

```bash
docker compose run --rm odoo bash -c "echo \"
company = env['res.company'].search([], limit=1)
env['account.chart.template'].try_loading('do', company=company, install_demo=False)
env.cr.commit()
print('Plan de cuentas cargado para:', company.name)
\" | odoo shell -d america --no-http 2>/dev/null"
```

Después de ejecutar, verificar que existan diarios en:  
`Contabilidad → Configuración → Diarios`

Deben aparecer: **Banco**, **Efectivo**, **Facturas de clientes**, **Facturas de proveedores**, etc.

### 9.3 Configurar tipos de comprobantes (NCF)

`Contabilidad → Configuración → Tipos de Comprobante Fiscal`

Crear los tipos que apliquen al negocio:

| Tipo | Prefijo | Secuencia |
|---|---|---|
| Crédito Fiscal | B01 | E.g. B010000000001 |
| Consumo | B02 | E.g. B020000000001 |
| Nota de Débito | B03 | |
| Nota de Crédito | B04 | |
| Compras (proveedor) | B11 | |
| Gastos Menores | B13 | |
| Gubernamental | B14 | |
| Exportaciones | B15 | |
| e-CF Crédito Fiscal | E31 | E.g. E310000000001 |
| e-CF Consumo | E32 | E.g. E320000000001 |
| e-CF Nota de Débito | E33 | |
| e-CF Nota de Crédito | E34 | |

> A partir de 2024 la DGII exige Comprobantes Fiscales Electrónicos (e-CF) con prefijo `E`. Los `B` son los comprobantes en papel legacy aún válidos en transición.

### 9.4 Asignar tipos de comprobante a diarios

`Contabilidad → Configuración → Diarios → (seleccionar diario) → Comprobantes Fiscales`

- **Facturas de clientes:** asignar B02 (consumo) o E32, y B01/E31 (crédito fiscal)
- **Notas de crédito clientes:** B04 / E34
- **Facturas de proveedores:** B11

### 9.5 Configurar el Punto de Venta

`Punto de Venta → Configuración → Ajustes → (seleccionar POS)`

- **Comprobante por defecto:** B02 Consumo (o E32 para e-CF)
- **Diario de pago:** Efectivo + los métodos que se usen
- **Impresora de recibos:** configurar si aplica

### 9.6 Configurar tasas de cambio automáticas

`Ajustes → Técnico → Acciones planificadas → "Currency: Automatically update once a day"`

- **Proveedor de tasa:** BCRD (Banco Central RD) o DGII
- **Intervalo:** Diario

O manual: `Contabilidad → Configuración → Monedas → USD → actualizar tasa`

### 9.7 Desactivar el sidebar de apps (por usuario)

Si el panel lateral izquierdo de apps molesta:

`Avatar (esquina superior derecha) → Preferencias → Sidebar Type → Invisible`

O via shell para todos los usuarios:
```bash
docker compose run --rm odoo bash -c "echo \"
env['res.users'].search([]).write({'sidebar_type': 'invisible'})
env.cr.commit()
\" | odoo shell -d america --no-http 2>/dev/null"
```

### 9.8 Configurar o desactivar el ribbon "TEST"

El módulo `web_environment_ribbon` muestra una cinta roja cuando detecta que no es producción.

Para **desactivarlo completamente**: `Ajustes → Técnico → Interfaz de usuario → Ribbon → eliminar o dejar en blanco`

Para **configurarlo** (ej. mostrar "PRODUCCIÓN"):  
`Ajustes → Técnico → Interfaz de usuario → Ribbon → Name: PRODUCCIÓN, Color: verde`

---

## 10. Módulos pendientes (no instalados por defecto)

| Módulo | Acción |
|---|---|
| `l10n_do_withholding_certification` | Instalar desde Aplicaciones (sin blockers) |
| `l10n_do_fiscal_reports_async` | Instalar desde Aplicaciones (requiere `l10n_do_fiscal_reports`) |
| `l10n_do_accounting_reports` | **Bloqueado** — requiere `account_reports` Enterprise |

---

## 11. Verificación final

```bash
# Todos los servicios healthy
docker compose ps

# Odoo responde
curl -s http://localhost:8069/web/health | python3 -m json.tool

# API DGII operativa
curl -s http://localhost:8080/health | python3 -m json.tool

# Consultar RNC de prueba (DGII)
curl -s "http://localhost:8080/api/rnc/401001562"
```

---

## 12. Resumen de repos y commits

| Repo | URL | Branch/Commit |
|---|---|---|
| l10n-dominicana | github.com/jorgeh45/l10n-dominicana | 18.0 |
| custom_sol | github.com/jorgeh45/custom_sol | main |
| OCA/web | github.com/OCA/web | 18.0 (sparse) |
| OCA/server-tools | github.com/OCA/server-tools | 18.0 (sparse) |
| muk-it/odoo-modules | github.com/muk-it/odoo-modules | 18.0 (sparse) + **ver Sección 5** |

---

## 13. Problemas conocidos y soluciones

| Problema | Causa | Solución |
|---|---|---|
| Pantalla blanca al cargar | `web_company_color` instalado | No instalar ese módulo |
| Menú apps se abre y cierra | `muk_web_theme` sobreescribe `AppsMenu` de `web_responsive` | Aplicar Parche 2 (Sección 5) |
| OWL crash `//Dropdown not found` | `web_responsive` ya eliminó el `Dropdown` antes de que `muk_web_theme` lo busque | Aplicar Parche 1 (Sección 5) |
| Sin diarios de contabilidad | Plan de cuentas no cargado | Ejecutar `try_loading('do', ...)` (Sección 9.2) |
| `NoneType.items()` en POS | Bug en `pos_online_payment` al cerrar sesión sin pagos online | Ya corregido por `pos_online_payment_fix` |
| `ir.cron` campo `numbercall` | Campo eliminado en Odoo 18 | No usar `numbercall` en XMLs de cron |
