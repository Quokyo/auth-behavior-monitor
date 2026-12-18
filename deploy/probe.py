"""Disposable synthetic client. Read ephemeral settings from stdin on the CI network only."""

import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.request

import pyotp


def fetch(client, url, path, *, data=None, csrf=None, status=200):
    headers = {
        "Origin": url,
        "X-Forwarded-For": "192.0.2.1",
        "X-Forwarded-Proto": "http",
        "Forwarded": "for=192.0.2.3",
        "X-Real-IP": "192.0.2.4",
    }
    if data:
        headers.update({"Content-Type": "application/json", "X-CSRFToken": csrf})
    req = urllib.request.Request(
        url + path, data=json.dumps(data).encode() if data else None, headers=headers
    )
    try:
        rsp = client.open(req, timeout=8)
    except urllib.error.HTTPError as error:
        rsp = error
    with rsp:
        assert rsp.status == status, (path, rsp.status)
        if status != 200:
            return
        assert not rsp.headers.get("Server")
        assert "max-age=" in rsp.headers["Strict-Transport-Security"]
        assert rsp.headers.get("X-Frame-Options") == "DENY"
        if path == "/":
            assert b"/assets/" in rsp.read()
            return
        return json.load(rsp)


def main():
    job = json.load(sys.stdin)
    cookies = http.cookiejar.CookieJar()
    client = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(cookies)
    )
    for role, url in job["urls"].items():
        health = fetch(client, url, "/health")
        assert health["ok"] and health["service"] == role and not health.get("run")
        fetch(client, url, "/")
        state = fetch(client, url, "/api/state")
        assert state["remote"] and not state["setup"] and not state["user"]
        cookie = next(c for c in cookies if c.name == "__Host-abm_" + role + "_csrf")
        assert cookie.secure and cookie.has_nonstandard_attr("HttpOnly")
        assert cookie.get_nonstandard_attr("SameSite") == "Strict"
        assert not cookie.domain_specified and cookie.path == "/"
        fetch(
            client,
            url,
            "/api/login",
            data={"ignored": "x" * 70000},
            csrf=state["csrf"],
            status=413,
        )
    if "console" not in job["urls"]:
        return
    url = job["urls"]["console"]
    fetch(client, url, "/api/control", status=401)
    csrf = fetch(client, url, "/api/state")["csrf"]
    payload = {"username": "synthetic", "password": job["password"]}
    fetch(client, url, "/api/login", data=payload, csrf=csrf, status=401)
    payload["otp"] = pyotp.TOTP(job["otp"]).now()
    fetch(client, url, "/api/login", data=payload, csrf=csrf)
    assert fetch(client, url, "/api/state")["user"]["owner"]
    for _ in range(35):
        sites = fetch(client, url, "/api/control")["sites"]
        if {s["site"] for s in sites} == {"shop", "office"} and all(
            s["connected"] and s["current"] == s["active"] > 0 for s in sites
        ):
            return
        time.sleep(1)
    raise RuntimeError("The two sites did not confirm the signed policy")


if __name__ == "__main__":
    main()
