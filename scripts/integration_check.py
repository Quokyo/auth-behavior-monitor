"""Exercise the public client over real, disposable loopback TLS and HTTP."""

import ipaddress
import json
import os
import secrets
import ssl
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from integrations.python import example  # noqa: E402
from integrations.python.abm_client import Client, ProtocolError  # noqa: E402
from scripts.smoke import Lab, credentials  # noqa: E402

LOOPBACK = "127.0.0.1"
TEST_IP = "192.0.2.7"


def tls_context(home):
    # Trust is scoped to the test client. No system certificate store is modified.
    now = datetime.now(timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "ABM loopback test")])

    def issue(name, key, authority):
        public = key.public_key()
        certificate = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(ca)
            .serial_number(x509.random_serial_number())
            .public_key(public)
            .not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(minutes=15))
            .add_extension(x509.BasicConstraints(ca=authority, path_length=None), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False
            )
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=authority,
                    crl_sign=authority,
                    encipher_only=False,
                    decipher_only=False,
                ),
                True,
            )
        )
        if not authority:
            certificate = certificate.add_extension(
                x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(LOOPBACK))]), False
            ).add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), False)
        return certificate.sign(ca_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)

    (home / "ca.crt").write_bytes(issue(ca, ca_key, True))
    key = ec.generate_private_key(ec.SECP256R1())
    leaf = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, LOOPBACK)])
    (home / "leaf.crt").write_bytes(issue(leaf, key, False))
    (home / "leaf.key").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(home / "leaf.crt", home / "leaf.key")
    return context


@contextmanager
def local_https(home, port):
    class Gateway(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path not in ("/v1/sync", "/v1/assess", "/v1/report", "/v1/label", "/v1/forget"):
                return self.send_error(404)
            length = int(self.headers["Content-Length"])
            if not 0 < length <= 65536:
                return self.send_error(413)
            data = self.rfile.read(length)
            assert TEST_IP.encode() not in data and b"192.0.2.0" not in data
            assert b'"password":' not in data and b'"username":' not in data
            if "event" in (payload := json.loads(data)):
                assert payload["event"]["group"] == "" and payload["event"]["simulated"] is False
            headers = {
                k: self.headers[k]
                for k in ("Content-Type", "X-ABM-Time", "X-ABM-Signature", "X-ABM-Site")
            }
            upstream = HTTPConnection(LOOPBACK, port, timeout=5)
            try:
                upstream.request("POST", self.path, data, headers)
                with upstream.getresponse() as response:
                    self.send_response(response.status)
                    for name in ("Content-Type", "X-ABM-Signature"):
                        if value := response.getheader(name):
                            self.send_header(name, value)
                    self.end_headers()
                    self.wfile.write(response.read(65537))
            finally:
                upstream.close()

    with ThreadingHTTPServer((LOOPBACK, 0), Gateway) as server:
        server.socket = tls_context(home).wrap_socket(server.socket, server_side=True)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"https://{LOOPBACK}:{server.server_port}"
        finally:
            server.shutdown()
            worker.join(timeout=5)


def rejected(call):
    try:
        call()
    except ProtocolError:
        return
    raise AssertionError("Expected a protocol error")


def exercise(client, admin):
    site = client.site
    assert client.sync() == () and client.version == 1
    sid, subject = str(uuid4()), str(uuid4())
    fields = dict(subject=subject, sid=sid, remote_addr=TEST_IP)
    decision = example.check_login(client, **fields, identity_ok=True, failures=0)
    assert not decision.fallback
    assert client.assess(decision.event) == decision
    if decision.action == "challenge":
        client.report(decision, "waiting")
        outcome = "verified"
    else:
        outcome = "denied" if decision.action == "deny" else "ok"
    client.report(decision, outcome)
    client.report(decision, outcome)
    client.label(subject, decision.event.eid, "unknown")
    events = admin.get("events")["events"]
    assert len(events) == 1 and events[0]["label"] == "unknown" and not events[0]["trusted"]
    assert events[0]["outcome"] == outcome and events[0]["site"] == site
    assert not events[0]["context"]["group"] and not events[0]["context"]["simulated"]
    print(f"{site} · политика {client.version} · оценка {decision.score} · {decision.action}")

    now = int(time.time())
    snapshot = {
        **{k: fields[k] for k in ("sid", "subject")},
        "started": now,
        "last": now,
        "expires": now + 60,
        "os": "unknown",
        "browser": "unknown",
    }
    client.sync(sessions=[snapshot])
    admin.post("stop", site=site, sid=sid)
    active = {sid}
    done = example.refresh(client, sessions=[snapshot], revoke=active.remove)
    assert done == (sid,) and not active
    assert client.sync(closed=done) == ()
    version = next(x for x in admin.get("control")["sites"] if x["site"] == site)
    assert version["active"] == client.version and version["stops"][0]["confirmed"]

    admin.post("pause", site=site, paused=True)
    disconnected = example.check_login(
        client, subject=subject, sid=str(uuid4()), identity_ok=True, failures=0, remote_addr=TEST_IP
    )
    assert disconnected.fallback and disconnected.score is None
    admin.post("pause", site=site, paused=False)
    client.report(disconnected, "expired")
    assert admin.get("events")["events"][0]["fallback"]
    client.forget(subject)
    assert not admin.get("events")["events"]
    rejected(lambda: client.report(decision, outcome))
    print(f"{site} · отзыв сеанса, резервный ответ {disconnected.action} и удаление проверены")


def main():
    clean = {k: v for k, v in os.environ.items() if not k.startswith("ABM_")}
    with patch.dict(os.environ, clean, clear=True), tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        with Lab(home) as lab:
            lab.start("console")
            admin = lab.clients["console"]
            admin.post("register", credentials())
            with local_https(home, lab.base) as url:
                for site in ("shop", "office"):
                    key = (home / f"{site}_key.secret").read_text("ascii")
                    private = secrets.token_hex(32)
                    rejected(Client(url, site, key, private).sync)
                    cfg = {"ca_file": home / "ca.crt", "timeout": 5}
                    rejected(Client(url, site, secrets.token_hex(32), private, **cfg).sync)
                    exercise(Client(url, site, key, private, **cfg), admin)
    print("Оба сайта прошли проверку пяти методов API. Временный стенд удалён.")


if __name__ == "__main__":
    main()
