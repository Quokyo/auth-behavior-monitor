"""Build two private Compose bundles offline. No commands run on remote machines."""

import argparse
import ipaddress
import json
import os
import re
import secrets
import stat
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ROLES = ("console", "shop", "office")
NODES = {"sites": ("shop", "office"), "analysis": ("console",)}
POSTGRES = (
    "postgres:18-bookworm@sha256:d61945156bb80d74caf2b77220d826eca2c1bc4e28fc8d9a4b3b7addd490ad3d"
)
CADDY = "caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0"
EDGE = "abm-ci-only"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def outside_git(path):
    resolved = path.expanduser().resolve()
    for parent in (resolved, *resolved.parents):
        require(parent != REPO and not (parent / ".git").exists(), "Выберите каталог вне Git")
    return resolved


def private(path):
    root = outside_git(path)
    require(root.is_dir(), "Не найден каталог настроек")
    if os.name == "posix":
        require(
            root.stat().st_uid == os.geteuid() and not stat.S_IMODE(root.stat().st_mode) & 0o077,
            "Закройте доступ к каталогу для других пользователей",
        )
    return root


def write(path, value, mode=0o444):
    raw = (
        value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    )
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        if os.name == "posix":
            os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def checked_domain(candidate):
    host = candidate.lower()
    labels = host.split(".")
    require(
        len(labels) >= 2
        and len(host) <= 253
        and labels[-1].isalpha()
        and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels),
        "Нужно полное доменное имя без схемы, пути и порта",
    )
    return host


def edge_config(roles, domains, isolated):
    # The proxy owns the address headers. Incoming forwarded headers are never trusted.
    tls = "tls /etc/caddy/site.crt /etc/caddy/site.key" if isolated else ""
    global_settings = """{
    admin off
    persist_config off
    log default {
        output discard
    }
    servers {
        protocols h1 h2
        max_header_size 16kb
        timeouts {
            read_header 8s
            read_body 15s
            write 210s
            idle 60s
        }
    }
}
"""
    sites = []
    for role in roles:
        port = 8740 + ROLES.index(role)
        sites.append(f"""
https://{domains[role]} {{
    {tls}
    request_body {{
        max_size 65536
    }}
    header -Server
    request_header -X-Forwarded-For
    request_header -X-Forwarded-Proto
    reverse_proxy via-{role}:{port} {{
        header_up -Forwarded
        header_up -X-Real-IP
        header_up Host {domains[role]}
        header_down -Server
        transport http {{
            dial_timeout 3s
            response_header_timeout 190s
        }}
    }}
}}
""")
    lines = (global_settings + "".join(sites)).splitlines()
    return (
        "\n".join(
            "\t" * ((len(s) - len(s.lstrip())) // 4) + s.strip()
            for s in lines
            if s.strip() or not s
        )
        + "\n"
    )


def bind(source, target):
    return {
        "type": "bind",
        "source": "./" + source,
        "target": target,
        "read_only": True,
        "bind": {"create_host_path": False},
    }


def check(test):
    return {"test": test, "start_period": "15s", "interval": "6s", "timeout": "7s", "retries": 15}


def database(role):
    return {
        "image": POSTGRES,
        "restart": "unless-stopped",
        "logging": {"driver": "none"},
        "network_mode": "none",
        "init": False,  # The final postgres process, unlike the temporary init DB, is PID 1.
        "environment": {
            "ABM_ROLE": role,
            "POSTGRES_PASSWORD_FILE": "/run/secrets/admin",
            "POSTGRES_INITDB_ARGS": "--auth-local=scram-sha-256 --auth-host=scram-sha-256",
        },
        "command": [
            "postgres",
            "-c",
            "listen_addresses=",
            "-c",
            "log_statement=none",
            "-c",
            "log_min_error_statement=panic",
            "-c",
            "log_error_verbosity=terse",
            "-c",
            "max_connections=48",
        ],
        "volumes": [
            f"data-{role}:/var/lib/postgresql",
            f"socket-{role}:/var/run/postgresql",
            bind(f"{role}.admin.key", "/run/secrets/admin"),
            bind(f"{role}.database.key", "/run/secrets/password"),
            bind("init-db.sh", "/docker-entrypoint-initdb.d/10-abm.sh"),
        ],
        "healthcheck": check(
            [
                "CMD-SHELL",
                'test "$$(head -n1 "$$PGDATA/postmaster.pid")" = 1 && '
                'PGPASSWORD="$$(cat /run/secrets/password)" psql -X -w -U abm_app -d abm '
                '-Atqc "SELECT role FROM abm_node_marker" | grep -Fxq "$$ABM_ROLE"',
            ]
        ),
        "stop_grace_period": "60s",
    }


def service(role, domains, image, address, isolated):
    env = {
        "ABM_ROLE": role,
        "ABM_PUBLIC": "1",
        "ABM_BIND": "0.0.0.0",
        "ABM_HOME": "/tmp/abm",
        "ABM_TRUSTED_PROXY": address,
        "ABM_PILOT_OPEN": "0",
        "ABM_CONTACT": "",
        "ABM_PILOT_END": "0",
        **{f"ABM_{s.upper()}_URL": "https://" + domains[s] for s in ROLES},
        "PGHOST": "/var/run/postgresql",
        "PGDATABASE": "abm",
        "PGUSER": "abm_app",
        "PGSSLMODE": "disable",
        "PGCONNECT_TIMEOUT": "4",
    }
    networks = {role: {"aliases": [f"via-{role}"]}}
    volumes = [
        f"socket-{role}:/var/run/postgresql:ro",
        bind(role + ".key", "/run/secrets/service.json"),
    ]
    if isolated:
        env["SSL_CERT_FILE"] = "/etc/abm/ci-root.crt"
        volumes.append(bind("ci-root.crt", "/etc/abm/ci-root.crt"))
        networks["lab"] = {}
    return {
        "image": image,
        "pull_policy": "never",
        "restart": "unless-stopped",
        "init": True,
        "logging": {"driver": "none"},
        "read_only": True,
        "security_opt": ["no-new-privileges:true"],
        "cap_drop": ["ALL"],
        "tmpfs": ["/tmp:rw,noexec,nosuid,nodev,size=128m,mode=1777"],
        "pids_limit": 192,
        "environment": env,
        "networks": networks,
        "depends_on": {"db-" + role: {"condition": "service_healthy"}},
        "volumes": volumes,
        "healthcheck": check(["CMD", "python", "deploy/entrypoint.py", "health"]),
        "stop_grace_period": "25s",
    }


def compose(node, domains, image, pool, isolated=False):
    roles = NODES[node]
    networks = {}
    volumes = {"edge-data": {}, "edge-config": {}}
    services = {}
    proxy = {
        "image": CADDY,
        "restart": "unless-stopped",
        "logging": {"driver": "none"},
        "read_only": True,
        "security_opt": ["no-new-privileges:true"],
        "cap_drop": ["ALL"],
        "cap_add": ["NET_BIND_SERVICE"],
        "tmpfs": ["/tmp:nosuid,nodev,noexec,size=16m"],
        "networks": {},
        "volumes": [
            "edge-data:/data",
            "edge-config:/config",
            bind("Caddyfile", "/etc/caddy/Caddyfile"),
        ],
        "depends_on": {role: {"condition": "service_healthy"} for role in roles},
    }
    if isolated:
        networks["lab"] = {"external": True, "name": EDGE}
        proxy["networks"]["lab"] = {"aliases": [domains[s] for s in roles]}
        proxy["volumes"].extend(
            [bind("site.crt", "/etc/caddy/site.crt"), bind("site.key", "/etc/caddy/site.key")]
        )
    else:
        proxy["ports"] = ["80:80/tcp", "443:443/tcp"]
    for role in roles:
        subnet = list(pool.subnets(new_prefix=28))[ROLES.index(role)]
        gateway = str(subnet[2])
        # Keep the proxy's trusted address out of the dynamic pool even when
        # Compose starts application replicas or migrations before Caddy.
        ipam = {"subnet": str(subnet), "ip_range": str(list(subnet.subnets())[1])}
        networks[role] = {"internal": isolated, "ipam": {"config": [ipam]}}
        proxy["networks"][role] = {"ipv4_address": gateway}
        volumes[f"data-{role}"] = {}
        volumes[f"socket-{role}"] = {}
        services["db-" + role] = database(role)
        services[role] = service(role, domains, image, gateway, isolated)
    services["edge"] = proxy
    name = "abm-" + ("ci-" if isolated else "") + node
    return {"name": name, "services": services, "networks": networks, "volumes": volumes}


def check_image(image):
    require(
        re.fullmatch(r"[a-z0-9][a-z0-9._/-]*:[a-zA-Z0-9][a-zA-Z0-9_.-]*", image)
        and not image.endswith(":latest"),
        "Нужен локальный тег версии образа",
    )


def generate(root, domains, image, cidr="172.29.244.0/24", *, isolated=False):
    path = outside_git(root)
    require(not path.exists(), "Укажите новый каталог. Существующие ключи не заменены.")
    domains = {s: checked_domain(domains[s]) for s in ROLES}
    require(len(set(domains.values())) == 3, "Для каждой службы нужен отдельный домен")
    check_image(image)
    pool = ipaddress.ip_network(cidr)
    require(
        pool.version == 4
        and pool.prefixlen == 24
        and any(
            pool.subnet_of(ipaddress.ip_network(block))
            for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        ),
        "Выберите свободную частную подсеть IPv4 /24",
    )
    keys = {site: secrets.token_hex(32) for site in ("shop", "office")}
    path.mkdir(mode=0o700, parents=True)
    for node, roles in NODES.items():
        dest = path / node
        dest.mkdir(mode=0o700)
        write(dest / "Caddyfile", edge_config(roles, domains, isolated))
        write(dest / "init-db.sh", (REPO / "deploy/init-db.sh").read_text("utf8"), 0o555)
        write(dest / "compose.yaml", compose(node, domains, image, pool, isolated), 0o600)
        write(dest / "backup.auth.key", secrets.token_hex(32), 0o600)
        for role in roles:
            password = secrets.token_hex(32)
            write(dest / (role + ".admin.key"), secrets.token_hex(32))
            write(dest / (role + ".database.key"), password)
            service_keys = {
                "PGPASSWORD": password,
                f"ABM_{role.upper()}_SECRET": secrets.token_hex(32),
            }
            for site, k in keys.items():
                if role in ("console", site):
                    service_keys[f"ABM_{site.upper()}_KEY"] = k
            write(dest / (role + ".key"), service_keys)
    return path


def release(root, image):
    root = private(root)
    check_image(image)
    for node, roles in NODES.items():
        path = private(root / node) / "compose.yaml"
        data = json.loads(path.read_text("utf8"))
        for role in roles:
            data["services"][role]["image"] = image
        write(path, data, 0o600)


def pilot(root, contact="", end=0):
    root = private(root)
    if end:
        require(
            time.time() < end <= 253402300799
            and len(contact.strip()) >= 4
            and len(contact) <= 200
            and "$" not in contact
            and contact.isprintable(),
            "Укажите будущую дату завершения и публичный контакт",
        )
    for node, roles in NODES.items():
        path = private(root / node) / "compose.yaml"
        data = json.loads(path.read_text("utf8"))
        for role in roles:
            data["services"][role]["environment"].update(
                ABM_PILOT_OPEN="1" if end else "0", ABM_CONTACT=contact, ABM_PILOT_END=str(end)
            )
        write(path, data, 0o600)


def rotate(root, site, finish=False):
    root = private(root)
    require(site in NODES["sites"], "Выберите сайт")
    path = private(root / "analysis") / "console.key"
    app_path = private(root / "sites") / (site + ".key")
    console = json.loads(path.read_text("utf8"))
    app = json.loads(app_path.read_text("utf8"))
    key = "ABM_" + site.upper() + "_KEY"
    previous = "ABM_" + site.upper() + "_PREVIOUS_KEY"
    if finish:
        require(previous in console and console[key] == app[key], "Проверьте этап ротации")
        console.pop(previous)
        write(path, console)
    else:
        if previous in console:
            # Resume a stage interrupted between the two atomic replacements.
            require(console[previous] == app[key], "Переход уже начат. Сначала завершите его.")
        else:
            require(console[key] == app[key], "Узлы имеют разные текущие ключи")
            console[previous] = app[key]
            console[key] = secrets.token_hex(32)
            write(path, console)
        app[key] = console[key]
        write(app_path, app)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    commands = parser.add_subparsers(dest="action", required=True)
    create = commands.add_parser("init")
    for role in ROLES:
        create.add_argument("--" + role, required=True)
    create.add_argument("--image", required=True)
    create.add_argument("--cidr", default="172.29.244.0/24")
    commands.add_parser("release").add_argument("--image", required=True)
    pilot_on = commands.add_parser("open-pilot")
    pilot_on.add_argument("--contact", required=True)
    pilot_on.add_argument("--end", type=int, required=True, help="Unix seconds")
    commands.add_parser("close-pilot")
    change = commands.add_parser("rotate")
    change.add_argument("--site", choices=NODES["sites"], required=True)
    change.add_argument("--finish", action="store_true")
    args = parser.parse_args()
    if os.name != "posix":
        raise SystemExit("Use the deployment tools on Linux or macOS with POSIX file permissions.")
    try:
        if args.action == "init":
            generate(args.root, vars(args), args.image, args.cidr)
        elif args.action == "release":
            release(args.root, args.image)
        elif args.action == "rotate":
            rotate(args.root, args.site, args.finish)
        elif args.action == "open-pilot":
            require(args.end > 0, "Нужна дата завершения")
            pilot(args.root, args.contact, args.end)
        else:
            pilot(args.root)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print("Локальная конфигурация записана. Обновляйте узлы по инструкции в docs/deployment.md.")


if __name__ == "__main__":
    main()
