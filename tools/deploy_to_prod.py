#!/usr/bin/env python3
"""
deploy_to_prod.py — Sube los datos al servidor de producción y arranca el import allá.

El import corre con nohup en el servidor — si cierras la terminal local, sigue corriendo.

Modos de conexión:
  A) SSH directo al host del servidor:
       python3 deploy_to_prod.py \\
           --server   ubuntu@produccion.midominio.com \\
           --remote-dir /opt/migration \\
           --odoo-url   http://localhost:8069 \\
           --odoo-db    production_db \\
           --odoo-user  admin \\
           --odoo-password admin

  B) Via Docker (si no hay Python3 en el host):
       python3 deploy_to_prod.py \\
           --server    ubuntu@produccion.midominio.com \\
           --docker    odoo18_do_web \\
           --odoo-url  http://localhost:8069 \\
           --odoo-db   production_db \\
           --odoo-user admin \\
           --odoo-password admin

Opciones adicionales:
  --ssh-key   ~/.ssh/id_rsa      Llave SSH (si no usa agente)
  --ssh-port  22                 Puerto SSH (default: 22)
  --no-images                    No subir imágenes
  --products-only                Solo importar productos
  --customers-only               Solo importar clientes
  --dry-run                      Simular sin escribir nada en Odoo
"""

import argparse
import subprocess
import sys
import textwrap
from pathlib import Path

HERE = Path(__file__).parent   # directorio tools/


# ─── Helpers SSH ─────────────────────────────────────────────────────────────

def ssh_args(args):
    """Construye los flags base de SSH."""
    flags = ["-o", "StrictHostKeyChecking=accept-new",
             "-o", "BatchMode=yes",
             "-o", "ConnectTimeout=15"]
    if args.ssh_key:
        flags += ["-i", args.ssh_key]
    if args.ssh_port != 22:
        flags += ["-p", str(args.ssh_port)]
    return flags


def run(cmd, desc="", check=True):
    """Ejecuta un comando mostrando qué hace."""
    if desc:
        print(f"  → {desc}")
    result = subprocess.run(cmd, capture_output=False, check=check)
    return result


def ssh_run(server, command, args, desc="", check=True):
    """Ejecuta un comando remoto via SSH."""
    cmd = ["ssh"] + ssh_args(args) + [server, command]
    return run(cmd, desc=desc, check=check)


def rsync_up(src, server, dest, args, desc=""):
    """Sube un directorio al servidor via rsync."""
    port_flag = ["-e", f"ssh -p {args.ssh_port}"] if args.ssh_port != 22 else []
    key_flag  = ["-e", f"ssh -i {args.ssh_key}"] if args.ssh_key else []
    e_flag    = ["-e", f"ssh -p {args.ssh_port} -i {args.ssh_key}"] if (args.ssh_key and args.ssh_port != 22) else \
                (["-e", f"ssh -p {args.ssh_port}"] if args.ssh_port != 22 else
                (["-e", f"ssh -i {args.ssh_key}"] if args.ssh_key else []))
    cmd = ["rsync", "-avz", "--progress"] + e_flag + [str(src), f"{server}:{dest}"]
    return run(cmd, desc=desc)


# ─── Deploy via SSH directo ───────────────────────────────────────────────────

def deploy_ssh(args):
    server     = args.server
    remote_dir = args.remote_dir
    odoo_url   = args.odoo_url
    odoo_db    = args.odoo_db
    odoo_user  = args.odoo_user
    odoo_pass  = args.odoo_password

    print(f"\n[1/4] Verificando conexión SSH a {server} …")
    ssh_run(server, "echo '✓ SSH OK' && python3 --version", args,
            desc="test SSH + python3")

    print(f"\n[2/4] Creando directorio remoto {remote_dir} …")
    ssh_run(server, f"mkdir -p {remote_dir}", args)

    print(f"\n[3/4] Subiendo archivos …")
    # Scripts de import
    for script in ["odoo_import.py", "odoo_import_customers.py"]:
        src = HERE / script
        if src.exists():
            rsync_up(src, server, f"{remote_dir}/", args, desc=script)

    # Datos exportados
    for folder, flag in [
        ("export_data",           not args.customers_only),
        ("export_data_customers", not args.products_only),
    ]:
        if flag and (HERE / folder).exists():
            rsync_up(HERE / folder, server, f"{remote_dir}/", args,
                     desc=f"{folder}/ (puede tardar por las imágenes)")

    print(f"\n[4/4] Arrancando imports en el servidor …")

    logs = []
    cmds = []

    if not args.customers_only:
        log = f"{remote_dir}/import_products.log"
        flags = _import_flags(args, remote_dir, "export_data", odoo_url, odoo_db, odoo_user, odoo_pass)
        cmds.append(
            f"cd {remote_dir} && "
            f"nohup python3 odoo_import.py {flags} > {log} 2>&1 & echo $! > {remote_dir}/pid_products.txt && "
            f"echo \"PID productos: $(cat {remote_dir}/pid_products.txt)\""
        )
        logs.append(log)

    if not args.products_only:
        log = f"{remote_dir}/import_customers.log"
        flags = _import_flags(args, remote_dir, "export_data_customers", odoo_url, odoo_db, odoo_user, odoo_pass,
                              customers=True)
        cmds.append(
            f"cd {remote_dir} && "
            f"nohup python3 odoo_import_customers.py {flags} > {log} 2>&1 & echo $! > {remote_dir}/pid_customers.txt && "
            f"echo \"PID clientes: $(cat {remote_dir}/pid_customers.txt)\""
        )
        logs.append(log)

    for cmd in cmds:
        ssh_run(server, cmd, args)

    _print_monitor_instructions(server, args, remote_dir, logs)


# ─── Deploy via Docker ────────────────────────────────────────────────────────

def deploy_docker(args):
    server      = args.server
    container   = args.docker
    remote_dir  = "/tmp/migration"
    odoo_url    = args.odoo_url
    odoo_db     = args.odoo_db
    odoo_user   = args.odoo_user
    odoo_pass   = args.odoo_password

    print(f"\n[1/4] Verificando conexión SSH a {server} …")
    ssh_run(server, f"echo '✓ SSH OK' && docker inspect {container} --format='container: {{{{.Name}}}}' 2>/dev/null || echo 'ERROR: contenedor {container} no encontrado'", args)

    print(f"\n[2/4] Copiando archivos al contenedor {container} …")
    # Primero al host temporal, luego docker cp al contenedor
    tmp = "/tmp/_migration_upload"
    ssh_run(server, f"mkdir -p {tmp}", args)

    for script in ["odoo_import.py", "odoo_import_customers.py"]:
        src = HERE / script
        if src.exists():
            rsync_up(src, server, f"{tmp}/", args, desc=script)

    for folder, flag in [
        ("export_data",           not args.customers_only),
        ("export_data_customers", not args.products_only),
    ]:
        if flag and (HERE / folder).exists():
            rsync_up(HERE / folder, server, f"{tmp}/", args, desc=folder)

    # docker cp host → contenedor
    print(f"  → docker cp {tmp}/ → {container}:{remote_dir}")
    ssh_run(server,
            f"docker exec {container} mkdir -p {remote_dir} && "
            f"docker cp {tmp}/. {container}:{remote_dir}/",
            args, desc="copiando al contenedor")

    print(f"\n[3/4] Verificando Python3 en el contenedor …")
    ssh_run(server, f"docker exec {container} python3 --version", args)

    print(f"\n[4/4] Arrancando imports dentro del contenedor …")

    logs = []

    if not args.customers_only:
        log = f"{remote_dir}/import_products.log"
        flags = _import_flags(args, remote_dir, "export_data", odoo_url, odoo_db, odoo_user, odoo_pass)
        cmd = (
            f"docker exec -d {container} bash -c "
            f"\"cd {remote_dir} && nohup python3 odoo_import.py {flags} "
            f"> {log} 2>&1 & echo \\$! > {remote_dir}/pid_products.txt\""
        )
        ssh_run(server, cmd, args, desc="iniciando import de productos")
        logs.append(f"docker exec {container} tail -f {log}")

    if not args.products_only:
        log = f"{remote_dir}/import_customers.log"
        flags = _import_flags(args, remote_dir, "export_data_customers", odoo_url, odoo_db, odoo_user, odoo_pass,
                              customers=True)
        cmd = (
            f"docker exec -d {container} bash -c "
            f"\"cd {remote_dir} && nohup python3 odoo_import_customers.py {flags} "
            f"> {log} 2>&1 & echo \\$! > {remote_dir}/pid_customers.txt\""
        )
        ssh_run(server, cmd, args, desc="iniciando import de clientes")
        logs.append(f"docker exec {container} tail -f {log}")

    _print_monitor_docker(server, args, container, remote_dir, logs)


# ─── Helpers ─────────────────────────────────────────────────────────────────

def _import_flags(args, remote_dir, folder, url, db, user, pw, customers=False):
    flags = [
        f"--input {remote_dir}/{folder}",
        f"--url {url}",
        f"--db {db}",
        f"--user {user}",
        f"--password {pw}",
    ]
    if args.no_images:
        flags.append("--no-images")
    if args.dry_run:
        flags.append("--dry-run")
    return " ".join(flags)


def _print_monitor_instructions(server, args, remote_dir, logs):
    ssh_base = f"ssh {' '.join(ssh_args(args))} {server}"
    print("\n" + "=" * 60)
    print("  ✅ IMPORT INICIADO EN EL SERVIDOR")
    print("=" * 60)
    print(f"\nPara monitorear el progreso (desde tu máquina):\n")
    for log in logs:
        print(f"  {ssh_base} \"tail -f {log}\"")
    print(f"\nPara verificar que sigue corriendo:")
    print(f"  {ssh_base} \"cat {remote_dir}/pid_products.txt | xargs ps -p 2>/dev/null || echo 'ya terminó'\"")
    print(f"\nSi se interrumpe, para reanudar:")
    print(f"  python3 deploy_to_prod.py {' '.join(sys.argv[1:])}  # mismo comando, retoma con checkpoint")
    print("=" * 60)


def _print_monitor_docker(server, args, container, remote_dir, logs):
    ssh_base = f"ssh {' '.join(ssh_args(args))} {server}"
    print("\n" + "=" * 60)
    print("  ✅ IMPORT INICIADO EN EL CONTENEDOR")
    print("=" * 60)
    print(f"\nPara monitorear el progreso:\n")
    for log in logs:
        print(f"  {ssh_base} \"{log}\"")
    print(f"\nPara verificar que sigue corriendo:")
    print(f"  {ssh_base} \"docker exec {container} cat {remote_dir}/pid_products.txt | xargs -I{{}} docker exec {container} ps -p {{}} 2>/dev/null || echo 'ya terminó'\"")
    print(f"\nSi se interrumpe, para reanudar:")
    print(f"  python3 deploy_to_prod.py {' '.join(sys.argv[1:])}  # mismo comando, retoma con checkpoint")
    print("=" * 60)


# ─── Main ────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(
        description="Sube datos al servidor de producción y arranca el import",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""
        Ejemplos:
          # SSH directo al host
          python3 deploy_to_prod.py \\
              --server ubuntu@mi-servidor.com \\
              --odoo-url http://localhost:8069 \\
              --odoo-db produccion \\
              --odoo-user admin --odoo-password admin123

          # Via Docker (si no hay Python3 en el host)
          python3 deploy_to_prod.py \\
              --server ubuntu@mi-servidor.com \\
              --docker odoo18_do_web \\
              --odoo-url http://localhost:8069 \\
              --odoo-db produccion \\
              --odoo-user admin --odoo-password admin123

          # Solo clientes, sin imágenes
          python3 deploy_to_prod.py --server ... --customers-only --no-images
        """)
    )

    # Conexión
    ap.add_argument("--server",       required=True, help="user@host del servidor de producción")
    ap.add_argument("--remote-dir",   default="/opt/migration", help="Carpeta en el servidor (default: /opt/migration)")
    ap.add_argument("--docker",       default="", help="Nombre del contenedor Docker (si no hay Python3 en el host)")
    ap.add_argument("--ssh-key",      default="", help="Llave SSH privada (ej: ~/.ssh/id_rsa)")
    ap.add_argument("--ssh-port",     type=int, default=22)

    # Odoo destino
    ap.add_argument("--odoo-url",      required=True, help="URL de Odoo en el servidor (ej: http://localhost:8069)")
    ap.add_argument("--odoo-db",       required=True, help="Nombre de la BD en Odoo")
    ap.add_argument("--odoo-user",     required=True)
    ap.add_argument("--odoo-password", required=True)

    # Opciones de import
    ap.add_argument("--no-images",      action="store_true", help="No subir imágenes")
    ap.add_argument("--products-only",  action="store_true", help="Solo importar productos")
    ap.add_argument("--customers-only", action="store_true", help="Solo importar clientes")
    ap.add_argument("--dry-run",        action="store_true", help="Simular sin escribir nada")

    args = ap.parse_args()

    # Validaciones
    if args.products_only and args.customers_only:
        raise SystemExit("✗ No puedes usar --products-only y --customers-only al mismo tiempo.")

    for folder, name in [("export_data", "productos"), ("export_data_customers", "clientes")]:
        if (HERE / folder).exists():
            print(f"  ✓ {folder}/ encontrado")
        else:
            if (name == "productos" and not args.customers_only) or \
               (name == "clientes"  and not args.products_only):
                raise SystemExit(f"✗ No se encontró {HERE/folder} — ejecuta primero el export.")

    print("=" * 60)
    print("  DEPLOY A PRODUCCIÓN")
    print(f"  Servidor : {args.server}")
    if args.docker:
        print(f"  Docker   : {args.docker}")
    print(f"  Odoo URL : {args.odoo_url}  BD: {args.odoo_db}")
    print(f"  Imágenes : {'NO' if args.no_images else 'SÍ'}")
    print("=" * 60)

    if args.docker:
        deploy_docker(args)
    else:
        deploy_ssh(args)


if __name__ == "__main__":
    main()
