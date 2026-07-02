<#
.SYNOPSIS
  Script completo de replicación — Odoo 18 Community + Localización Dominicana
  Secciones 1–13 de REPLICA_GUIDE.md. La Sección 9 se delega al test de Playwright.
.NOTES
  Requiere: Docker Desktop, Git, Node.js (para Playwright)
  Ejecutar desde la raíz del proyecto (C:\Users\jorge\sol-odoo-do)
#>

$ErrorActionPreference = 'Stop'
$ProjectRoot = $PSScriptRoot
$LogFile = Join-Path $ProjectRoot "setup-all.log"

function Log {
    param([string]$Msg)
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    "[$ts] $Msg" | Tee-Object -FilePath $LogFile -Append
}

function Run {
    param([string]$Cmd, [string]$Desc)
    Log ">>> $Desc"
    try {
        Invoke-Expression $Cmd
        if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) { throw "exit code $LASTEXITCODE" }
        Log "OK: $Desc"
    } catch {
        Log "FAIL: $Desc — $_"
        throw
    }
}

# ============================================================
# 1. PRERREQUISITOS
# ============================================================
Log "===== SECCIÓN 1: Prerrequisitos ====="

# Docker
$dockerOk = Get-Command docker -ErrorAction SilentlyContinue
if (-not $dockerOk) { throw "Docker no encontrado. Instale Docker Desktop." }
Log "Docker: $(docker --version)"

# Git
$gitOk = Get-Command git -ErrorAction SilentlyContinue
if (-not $gitOk) { throw "Git no encontrado." }
Log "Git: $(git --version)"

# Node (para Playwright)
$nodeOk = Get-Command node -ErrorAction SilentlyContinue
if (-not $nodeOk) { throw "Node.js no encontrado." }
Log "Node: $(node --version)"
$npmOk = Get-Command npm -ErrorAction SilentlyContinue
if ($npmOk) { Log "npm: $(npm --version)" }

# Puertos
$ports = @(8069, 5432, 8080)
foreach ($p in $ports) {
    $used = netstat -ano | Select-String ":$p\s"
    if ($used) { Log "WARN: Puerto $p en uso — puede causar conflictos" }
}

# ============================================================
# 2. ESTRUCTURA (ya existe si estamos en la raíz del proyecto)
# ============================================================
Log "===== SECCIÓN 2: Estructura de directorios ====="
$dirs = @(
    "addons/l10n-dominicana",
    "addons/custom",
    "addons/oca-web",
    "addons/oca-server-tools",
    "addons/muk-web",
    "config",
    "services/dgii-api"
)
foreach ($d in $dirs) {
    if (-not (Test-Path (Join-Path $ProjectRoot $d))) {
        New-Item -ItemType Directory -Path (Join-Path $ProjectRoot $d) -Force | Out-Null
    }
}
Log "Directorios listos"

# ============================================================
# 3. ARCHIVOS DE INFRAESTRUCTURA (validar que existen)
# ============================================================
Log "===== SECCIÓN 3: Archivos de infraestructura ====="
$reqFiles = @(
    "docker-compose.yml",
    ".env",
    "Dockerfile",
    "config/odoo.conf",
    "services/dgii-api/main.py",
    "services/dgii-api/requirements.txt",
    "services/dgii-api/Dockerfile"
)
foreach ($f in $reqFiles) {
    if (-not (Test-Path (Join-Path $ProjectRoot $f))) {
        Log "WARN: $f no encontrado — debe crearlo según REPLICA_GUIDE.md"
    }
}
Log "Archivos de infraestructura verificados"

# ============================================================
# 4. CLONAR REPOSITORIOS
# ============================================================
Log "===== SECCIÓN 4: Clonar repositorios ====="

# 4.1 l10n-dominicana
if (-not (Test-Path (Join-Path $ProjectRoot "addons/l10n-dominicana/.git"))) {
    Run "git clone -b 18.0 https://github.com/jorgeh45/l10n-dominicana.git `"$(Join-Path $ProjectRoot 'addons/l10n-dominicana')`"" "Clonar l10n-dominicana"
} else { Log "l10n-dominicana ya clonado" }

# 4.2 custom_sol
if (-not (Test-Path (Join-Path $ProjectRoot "addons/custom/.git"))) {
    Run "git clone https://github.com/jorgeh45/custom_sol.git `"$(Join-Path $ProjectRoot 'addons/custom')`"" "Clonar custom_sol"
} else { Log "custom_sol ya clonado" }

# 4.3 OCA/web (sparse)
$ocaWebPath = Join-Path $ProjectRoot "addons/oca-web"
if (-not (Test-Path (Join-Path $ocaWebPath ".git"))) {
    Run "git -C `"$ocaWebPath`" init" "Init oca-web"
    Run "git -C `"$ocaWebPath`" remote add origin https://github.com/OCA/web.git" "Remote oca-web"
    Run "git -C `"$ocaWebPath`" sparse-checkout init --cone" "Sparse oca-web"
    Run "git -C `"$ocaWebPath`" sparse-checkout set web_responsive web_theme_classic web_company_color web_dark_mode web_environment_ribbon" "Set sparse oca-web"
    Run "git -C `"$ocaWebPath`" fetch --depth=1 origin 18.0" "Fetch oca-web"
    Run "git -C `"$ocaWebPath`" checkout 18.0" "Checkout oca-web"
} else { Log "oca-web ya clonado" }

# 4.4 OCA/server-tools (sparse)
$ocaSTPath = Join-Path $ProjectRoot "addons/oca-server-tools"
if (-not (Test-Path (Join-Path $ocaSTPath ".git"))) {
    Run "git -C `"$ocaSTPath`" init" "Init oca-server-tools"
    Run "git -C `"$ocaSTPath`" remote add origin https://github.com/OCA/server-tools.git" "Remote oca-server-tools"
    Run "git -C `"$ocaSTPath`" sparse-checkout init --cone" "Sparse oca-server-tools"
    Run "git -C `"$ocaSTPath`" sparse-checkout set base_sparse_field_list_support" "Set sparse oca-server-tools"
    Run "git -C `"$ocaSTPath`" fetch --depth=1 origin 18.0" "Fetch oca-server-tools"
    Run "git -C `"$ocaSTPath`" checkout 18.0" "Checkout oca-server-tools"
} else { Log "oca-server-tools ya clonado" }

# 4.5 muk-web (sparse)
$mukPath = Join-Path $ProjectRoot "addons/muk-web"
if (-not (Test-Path (Join-Path $mukPath ".git"))) {
    Run "git -C `"$mukPath`" init" "Init muk-web"
    Run "git -C `"$mukPath`" remote add origin https://github.com/muk-it/odoo-modules.git" "Remote muk-web"
    Run "git -C `"$mukPath`" sparse-checkout init --cone" "Sparse muk-web"
    Run "git -C `"$mukPath`" sparse-checkout set muk_web_theme muk_web_colors muk_web_chatter muk_web_dialog muk_web_appsbar" "Set sparse muk-web"
    Run "git -C `"$mukPath`" fetch --depth=1 origin 18.0" "Fetch muk-web"
    Run "git -C `"$mukPath`" checkout 18.0" "Checkout muk-web"
} else { Log "muk-web ya clonado" }

# ============================================================
# 5. PARCHES MUK_WEB_THEME
# ============================================================
Log "===== SECCIÓN 5: Parches obligatorios ====="

$navbarXml = Join-Path $ProjectRoot "addons/muk-web/muk_web_theme/static/src/webclient/navbar/navbar.xml"
$navbarJs  = Join-Path $ProjectRoot "addons/muk-web/muk_web_theme/static/src/webclient/navbar/navbar.js"

# Parche 1: navbar.xml
$patch1 = @'
<?xml version="1.0" encoding="UTF-8" ?>
<templates xml:space="preserve">
</templates>
'@

if (Test-Path $navbarXml) {
    Set-Content -Path $navbarXml -Value $patch1 -Force
    Log "PATCH 1: navbar.xml aplicado"
} else {
    Log "WARN: navbar.xml no encontrado en $navbarXml"
}

# Parche 2: navbar.js
$patch2 = @'
import { patch } from '@web/core/utils/patch';
import { useService } from '@web/core/utils/hooks';
import { NavBar } from '@web/webclient/navbar/navbar';

patch(NavBar.prototype, {
    setup() {
        super.setup();
        this.appMenuService = useService('app_menu');
    },
});
'@

if (Test-Path $navbarJs) {
    Set-Content -Path $navbarJs -Value $patch2 -Force
    Log "PATCH 2: navbar.js aplicado"
} else {
    Log "WARN: navbar.js no encontrado en $navbarJs"
}

# ============================================================
# 6. PRIMER ARRANQUE (docker compose up --build)
# ============================================================
Log "===== SECCIÓN 6: Primer arranque ====="
Run "docker compose up -d --build 2>&1" "docker compose up --build"
Log "Esperando 30s a que Odoo termine de arrancar..."
Start-Sleep -Seconds 30
Run "docker compose ps" "Verificar servicios"

# ============================================================
# 7. CREAR BASE DE DATOS
# ============================================================
Log "===== SECCIÓN 7: Crear base de datos ====="
Log "Creando BD 'america' vía API de Odoo..."
try {
    $body = @{
        master_pwd = "admin_master_2024"
        name       = "america"
        login      = "admin"
        password   = "admin"
        lang       = "es_DO"
        country_code = "DO"
        demo       = $false
    } | ConvertTo-Json

    $r = Invoke-RestMethod -Uri "http://localhost:8069/web/database/create" -Method Post `
        -ContentType "application/json" -Body $body -TimeoutSec 120
    Log "BD 'america' creada exitosamente"
} catch {
    Log "WARN: No se pudo crear BD vía API ($_). Puede que ya exista."
}

# ============================================================
# 8. INSTALAR MÓDULOS
# ============================================================
Log "===== SECCIÓN 8: Instalar módulos ====="
Log "NOTA: Usamos docker exec porque 'docker compose run' puede fallar en este entorno."
Log "      Si docker exec falla, pruebe los comandos manualmente."

function Exec-Odoo {
    param([string]$Modules, [string]$Desc)
    Log "Instalando módulos: $Modules"
    $dockerExe = "C:\Program Files\Docker\Docker\resources\bin\docker"
    $cmd = "& `"$dockerExe`" exec -i odoo18_do_web odoo --config=/etc/odoo/odoo.conf -d america --init=$Modules --stop-after-init --no-http 2>&1"
    try {
        $result = Invoke-Expression $cmd
        $exitCode = $LASTEXITCODE
        if ($exitCode -and $exitCode -ne 0) {
            Log "WARN: $Desc (exit code $exitCode). Revise logs. Continuando..."
            $result | ForEach-Object { Log "  $_" }
        } else {
            Log "OK: $Desc"
        }
    } catch {
        Log "WARN: $Desc — $_ (continuando)"
    }
}

# 8.1 Localización dominicana base
Exec-Odoo "l10n_do,l10n_do_accounting,l10n_do_dgii_rnc,l10n_do_fiscal_reports,l10n_do_currency_rate_live,l10n_do_pos" "Módulos base DO"

# 8.2 Módulos custom
Exec-Odoo "currency_rate_live,l10n_do_dgii_rnc_local,l10n_do_partner_statement,pos_online_payment_fix,base_sparse_field" "Módulos custom base"

# 8.2b WhatsApp POS (l10n_do_pos_whatsapp)
Exec-Odoo "l10n_do_pos_whatsapp" "Módulo WhatsApp POS"

# 8.3 Módulos de tema
Exec-Odoo "web_responsive,web_dark_mode,web_environment_ribbon,muk_web_chatter,muk_web_dialog,muk_web_appsbar,muk_web_colors,muk_web_theme" "Módulos de tema"

# 8.4 Asegurar Odoo corriendo
Log "Reiniciando Odoo para finalizar instalación..."
& "C:\Program Files\Docker\Docker\resources\bin\docker" restart odoo18_do_web 2>&1 | Out-Null
Start-Sleep -Seconds 15

# ============================================================
# 9. CONFIGURACIÓN MANUAL — PLAYWRIGHT TEST
# ============================================================
Log "===== SECCIÓN 9: Configuración manual (vía Playwright) ====="

$playwrightDir = "C:\Users\jorge\Desktop\Backup\Practicas\PlayWright\Playwright-course-jm-consultant"
$testFile = "tests\odoo-18-do-config.spec.ts"

if (Test-Path (Join-Path $playwrightDir $testFile)) {
    Log "Ejecutando test de Playwright para Sección 9..."
    Push-Location $playwrightDir
    try {
        # Instalar dependencias si no están
        if (-not (Test-Path (Join-Path $playwrightDir "node_modules"))) {
            Run "npm install 2>&1" "npm install"
            Run "npx playwright install chromium msedge 2>&1" "playwright install browsers"
        }
        # Ejecutar con 1 worker para evitar conflictos de docker exec
        Run "npx playwright test `"$testFile`" --reporter=line --workers=1 2>&1" "Test Sección 9 (Playwright)"
        Log "✅ Sección 9 completada exitosamente via Playwright"
    } catch {
        Log "❌ Test de Playwright falló. Revise los detalles en test-results/"
        Log "   Puede ejecutarlo manualmente: npx playwright test `"$testFile`" --workers=1"
    } finally {
        Pop-Location
    }
} else {
    Log "WARN: Test de Playwright no encontrado en $playwrightDir\$testFile"
    Log "      Debe crear el test o ejecutar la Sección 9 manualmente según REPLICA_GUIDE.md"
}

# ============================================================
# 10. MÓDULOS PENDIENTES
# ============================================================
Log "===== SECCIÓN 10: Módulos pendientes ====="
Log "Módulos opcionales (instalar desde Aplicaciones si se desea):"
Log "  - l10n_do_withholding_certification"
Log "  - l10n_do_fiscal_reports_async"
Log "  - l10n_do_accounting_reports (BLOQUEADO — requiere Enterprise)"

# ============================================================
# 11. VERIFICACIÓN FINAL
# ============================================================
Log "===== SECCIÓN 11: Verificación final ====="

function Check-Url {
    param([string]$Url, [string]$Desc, [int]$Timeout = 30)
    try {
        $r = Invoke-WebRequest -Uri $Url -TimeoutSec $Timeout -UseBasicParsing
        if ($r.StatusCode -eq 200) {
            Log "OK: $Desc ($Url → $($r.StatusCode))"
            return $true
        } else {
            Log "WARN: $Desc ($Url → $($r.StatusCode))"
            return $false
        }
    } catch {
        Log "WARN: $Desc — $_"
        return $false
    }
}

Run "docker compose ps" "docker compose ps"
Check-Url "http://localhost:8069/web/health" "Odoo health"
Check-Url "http://localhost:8080/health" "DGII API health"

# Probar consulta RNC
try {
    $rnc = Invoke-RestMethod -Uri "http://localhost:8080/api/rnc/401001562" -TimeoutSec 30
    if ($rnc) { Log "OK: Consulta RNC exitosa" }
} catch {
    Log "WARN: Consulta RNC falló — $_"
}

# ============================================================
# 12-13: Solo informativo
# ============================================================
Log "===== SECCIÓN 12-13: Resumen y problemas conocidos ====="
Log "Revise REPLICA_GUIDE.md para detalles completos."
Log "Problemas conocidos: consulte Sección 13 de la guía."

# ============================================================
# RESUMEN FINAL
# ============================================================
Log "=" x 60
Log "  REPLICACIÓN COMPLETADA"
Log "  Odoo: http://localhost:8069"
Log "  Usuario: admin / admin"
Log "  Base de datos: america"
Log "  Log: $LogFile"
Log "=" x 60

Write-Host "`n✅ Script completado. Revise $LogFile para detalles." -ForegroundColor Green
