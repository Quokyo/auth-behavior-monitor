import ipaddress
import json
import os
import stat
import time

import pytest

from scripts import deploy


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


DOMAINS = {r: r + ".ci.test" for r in deploy.ROLES}


@pytest.fixture
def bundles(tmp_path):
    return deploy.generate(tmp_path / "nodes", DOMAINS, "local/abm:testing")


def test_isolated_bundles_and_public_surface(bundles):
    all_secrets = []
    envs = {}
    for node, roles in deploy.NODES.items():
        dest = bundles / node
        if os.name == "posix":
            assert stat.S_IMODE(dest.stat().st_mode) == 0o700
        spec = read(dest / "compose.yaml")
        proxy = spec["services"]["edge"]
        assert proxy["ports"] == ["80:80/tcp", "443:443/tcp"]
        assert set(spec["networks"]) == set(roles)
        caddy = (dest / "Caddyfile").read_text()
        assert "request_header -X-Forwarded-For" in caddy and "max_size 65536" in caddy
        for role in roles:
            app = spec["services"][role]
            db = spec["services"]["db-" + role]
            assert db["network_mode"] == "none"
            assert "ports" not in app and "ports" not in db
            assert set(app["networks"]) == {role}
            env = app["environment"]
            assert env["ABM_TRUSTED_PROXY"] == proxy["networks"][role]["ipv4_address"]
            pool = spec["networks"][role]["ipam"]["config"][0]
            proxy_ip = ipaddress.ip_address(env["ABM_TRUSTED_PROXY"])
            assert proxy_ip in ipaddress.ip_network(pool["subnet"])
            assert proxy_ip not in ipaddress.ip_network(pool["ip_range"])
            assert env["ABM_PILOT_OPEN"] == "0" and env["ABM_PUBLIC"] == "1"
            assert env["PGHOST"].startswith("/") and env["PGUSER"] != "postgres"
            assert app["read_only"] and app["cap_drop"] == ["ALL"]
            assert app["logging"]["driver"] == proxy["logging"]["driver"] == "none"
            profile = read(dest / (role + ".key"))
            envs[role] = profile
            all_secrets.extend(
                [
                    profile["PGPASSWORD"],
                    profile[f"ABM_{role.upper()}_SECRET"],
                    (dest / f"{role}.admin.key").read_text(),
                ]
            )
            assert profile["PGPASSWORD"] == (dest / f"{role}.database.key").read_text()
            assert f"via-{role}:" in caddy and DOMAINS[role] in caddy
            assert all(value not in json.dumps(spec) + caddy for value in profile.values())
            assert all(
                v["read_only"] and not v["bind"]["create_host_path"]
                for v in app["volumes"]
                if isinstance(v, dict)
            )
        assert not any((dest / f"{r}.key").exists() for r in set(deploy.ROLES) - set(roles))
    assert len(set(all_secrets)) == 9
    for role, other in (("shop", "office"), ("office", "shop")):
        key = f"ABM_{role.upper()}_KEY"
        assert envs["console"][key] == envs[role][key] and key not in envs[other]
        assert all(value not in envs[other].values() for value in envs[role].values())


def test_rollover_and_pilot(bundles):
    console = bundles / "analysis" / "console.key"
    app = bundles / "sites" / "shop.key"
    old = read(console)
    deploy.rotate(bundles, "shop")
    staged = read(console)
    assert staged["ABM_SHOP_PREVIOUS_KEY"] == old["ABM_SHOP_KEY"]
    assert staged["ABM_OFFICE_KEY"] == old["ABM_OFFICE_KEY"]
    assert staged["ABM_SHOP_KEY"] == read(app)["ABM_SHOP_KEY"] != old["ABM_SHOP_KEY"]
    with pytest.raises(ValueError):
        deploy.rotate(bundles, "shop")
    deploy.rotate(bundles, "shop", finish=True)
    assert "ABM_SHOP_PREVIOUS_KEY" not in read(console)
    with pytest.raises(ValueError):
        deploy.pilot(bundles, "support@example.test", int(time.time()) - 10)
    end = int(time.time()) + 600
    for contact in ["", "$CONFIG", "a\nheader"]:
        with pytest.raises(ValueError):
            deploy.pilot(bundles, contact, end)
    deploy.pilot(bundles, "support@example.test", end)
    for node, roles in deploy.NODES.items():
        for role in roles:
            env = read(bundles / node / "compose.yaml")["services"][role]["environment"]
            assert env["ABM_PILOT_OPEN"] == "1" and env["ABM_PILOT_END"] == str(end)
    deploy.pilot(bundles)
    assert (
        read(bundles / "sites" / "compose.yaml")["services"]["shop"]["environment"][
            "ABM_PILOT_OPEN"
        ]
        == "0"
    )


def test_reject_insecure_or_destructive_generation(tmp_path, bundles):
    with pytest.raises(ValueError):
        deploy.generate(bundles, DOMAINS, "local/abm:testing")
    for host in (
        "127.0.0.1",
        "localhost",
        "site.test:80",
        "bad.test\nreverse_proxy",
        "office.ci.test",
    ):
        with pytest.raises(ValueError):
            deploy.generate(tmp_path / "invalid", {**DOMAINS, "shop": host}, "local/abm:testing")
    for subnet in ("127.0.0.0/24", "8.8.8.0/24", "10.0.0.0/8"):
        with pytest.raises(ValueError):
            deploy.generate(tmp_path / "invalid", DOMAINS, "local/abm:testing", subnet)
    (tmp_path / ".git").mkdir()
    with pytest.raises(ValueError):
        deploy.generate(tmp_path / "invalid", DOMAINS, "local/abm:testing")
    assert not (tmp_path / "invalid").exists()


def test_ci_network_has_no_public_ports(tmp_path):
    nodes = deploy.generate(tmp_path / "nodes", DOMAINS, "local/abm:test", isolated=True)
    for node in deploy.NODES:
        spec = read(nodes / node / "compose.yaml")
        assert all("ports" not in s for s in spec["services"].values())
        assert all(n.get("internal") or n.get("external") for n in spec["networks"].values())
        assert "tls /etc/caddy/site.crt" in (nodes / node / "Caddyfile").read_text()


def test_release_only_changes_application_images(bundles):
    deploy.pilot(bundles, "support@example.test", int(time.time()) + 600)
    config = {path: read(path) for path in bundles.glob("*/compose.yaml")}
    keys = {path: path.read_bytes() for path in bundles.glob("*/*.key")}
    with pytest.raises(ValueError):
        deploy.release(bundles, "local/abm:latest")
    with pytest.raises(ValueError):
        deploy.pilot(bundles, "support@example.test", 253402300800)
    deploy.release(bundles, "local/abm:revision2")
    for path, spec in config.items():
        for role in deploy.NODES[path.parent.name]:
            spec["services"][role]["image"] = "local/abm:revision2"
        assert read(path) == spec
    assert keys == {path: path.read_bytes() for path in keys}
