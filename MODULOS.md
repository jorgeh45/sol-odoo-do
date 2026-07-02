# Estado de Módulos — Odoo 18 · América TD

> Base: `addons/l10n-dominicana` (yasmanycastillo/l10n-dominicana branch 18.0)  
> Custom: `addons/custom/`  
> OCA Web: `addons/oca-web/` (OCA/web branch 18.0, sparse)  
> OCA Server: `addons/oca-server-tools/` (OCA/server-tools branch 18.0, sparse)  
> Muk IT: `addons/muk-web/` (muk-it/odoo-modules branch 18.0, sparse)  
> BD: `america`

---

## ✅ Instalados

| Módulo | Descripción |
|---|---|
| `l10n_do` | Localización base República Dominicana (Odoo core) |
| `l10n_do_accounting` | Contabilidad dominicana — NCF, tipos de comprobante, diarios fiscales |
| `l10n_do_dgii_rnc` | Consulta RNC/Cédula contra API externa |
| `l10n_do_fiscal_reports` | Reportes fiscales DGII (606, 607, 608, IT-1) |
| `l10n_do_currency_rate_live` | Tasas de cambio automáticas (BCRD, DGII, bancos RD) |
| `l10n_do_pos` | Punto de Venta con soporte NCF |
| **`currency_rate_live`** *(custom stub)* | Stub community de `currency_rate_live` Enterprise — requerido por `l10n_do_currency_rate_live` |
| **`l10n_do_dgii_rnc_local`** *(custom)* | Redirige `l10n_do_dgii_rnc` al microservicio Docker local en lugar de consultoriahenca.com |
| **`l10n_do_partner_statement`** *(custom)* | Estado de cuenta por socio con columna NCF (alternativa community a `l10n_do_accounting_reports`) |
| **`pos_online_payment_fix`** *(custom)* | Parche a bug en `pos_online_payment._reconcile_account_move_lines` — `NoneType.items()` al cerrar sesión sin pagos online |
| **`l10n_do_pos_whatsapp`** *(custom)* | Envío de recibos POS vía WhatsApp — genera PDF, lo adjunta y abre wa.me con enlace de descarga. Sin Meta API. Valida teléfonos RD (+1-809/829/849). Plantilla configurable en Ajustes. |
| **`base_sparse_field`** *(custom stub)* | Stub de compatibilidad — `web_company_color` lo declara como dependencia pero en Odoo 18 los sparse fields son nativos del ORM |
| `web_responsive` *(OCA/web)* | Layout responsivo para backend — compatible con pantallas móviles y tablets |
| `web_dark_mode` *(OCA/web)* | Modo oscuro activable por usuario desde preferencias |
| `web_environment_ribbon` *(OCA/web)* | Cinta visual que identifica el ambiente (dev/test/producción) |
| `muk_web_chatter` *(muk-it)* | Chatter rediseñado — dependencia de `muk_web_theme` |
| `muk_web_dialog` *(muk-it)* | Diálogos mejorados — dependencia de `muk_web_theme` |
| `muk_web_appsbar` *(muk-it)* | Barra de aplicaciones rediseñada — dependencia de `muk_web_theme` |
| `muk_web_colors` *(muk-it)* | Paleta de colores personalizable — dependencia de `muk_web_theme` |
| `muk_web_theme` *(muk-it)* | Tema backend completo MuK — diseño moderno, responsivo, personalizable. **Requiere 2 parches de compatibilidad con Odoo 18.0-20260513 + web_responsive** (ver REPLICA_GUIDE.md §5) |

---

## 📦 Disponibles (no instalados)

| Módulo | Nota |
|---|---|
| `web_theme_classic` *(OCA/web)* | Tema clásico alternativo — disponible en `addons/oca-web/` pero **no instalado** para evitar conflicto con `muk_web_theme`. Instalar si se decide cambiar de tema. |
| `web_company_color` *(OCA/web)* | Personalización de colores por empresa — **incompatible con Odoo 18**: sirve SCSS dinámico en ruta `/static/` que devuelve 404 en Odoo 18, rompiendo el bundle de assets. Requiere fix upstream en OCA/web. |
| `base_sparse_field` *(custom stub)* | Solo era requerido por `web_company_color` — desactivado al desinstalar ese módulo. |

---

## ⏳ Pendientes de instalar

### `l10n_do_withholding_certification`
- **Qué hace:** Genera certificaciones de retención desde los pagos (ISR, ITBIS retenido)
- **Depende de:** `account`
- **Bloqueante:** Ninguno — se puede instalar directamente
- **Instalar:** `Aplicaciones → buscar "withholding" → Instalar`

---

### `l10n_do_fiscal_reports_async`
- **Qué hace:** Genera los reportes DGII (606, 607, etc.) en segundo plano via `ir.cron`, evitando timeouts en empresas con muchas transacciones
- **Depende de:** `l10n_do_fiscal_reports` ✅ (ya instalado)
- **Bloqueante:** Ninguno
- **Instalar:** `Aplicaciones → buscar "fiscal reports async" → Instalar`

---

### `l10n_do_accounting_reports`
- **Qué hace:** Integra la columna NCF en los reportes contables estándar de Odoo
- **Depende de:** `l10n_do_accounting` ✅ + **`account_reports`** ❌ (módulo Enterprise)
- **Bloqueante:** `account_reports` es Enterprise-only — no disponible en Community
- **Opciones:**
  1. Usar `l10n_do_partner_statement` (ya instalado) como alternativa community
  2. Crear un stub de `account_reports` similar a lo que se hizo con `currency_rate_live`
  3. Upgrade a Odoo Enterprise

---

## 🛠️ Servicios Docker

| Servicio | Puerto | Estado |
|---|---|---|
| `odoo18_do_web` | 8069 | ✅ |
| `odoo18_do_db` (PostgreSQL 16) | 5432 | ✅ |
| `odoo18_dgii_api` (FastAPI DGII) | 8080 | ✅ |

### API DGII local
- Descarga automática de `DGII_RNC.zip` al iniciar si no existe BD local
- Datos en volumen Docker `dgii_data` → `/data/dgii_rnc.db` (SQLite)
- Forzar actualización: `POST http://localhost:8080/api/reload`
- Health: `GET http://localhost:8080/health`
