"""Exercise two private Linux Compose projects on a disposable GitHub runner."""

import base64
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

if __package__:
    from . import deploy, deploy_backup, deploy_pilot
else:
    import deploy_backup
    import deploy_pilot

    import deploy

IMAGE = "local/abm:ci"
CLIENT = "172.29.246.220"
DOMAINS = deploy_pilot.DOMAINS


def run(*args, stdin="", capture=False, check=True):
    # No raw service logs, credentials or probe requests in public build output.
    result = subprocess.run(
        args, input=stdin, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    if check and result.returncode:
        # Only the tool and exit status leave the test process.
        raise RuntimeError(f"{Path(args[0]).name} exited with status {result.returncode}")
    if capture:
        return result.stdout.strip()


def certificates(root, domains):
    """Use a private throwaway CA. No DNS registration or external issuer."""
    ca = root / "root.crt"
    key = root / "root.key"
    run(
        "openssl",
        "req",
        "-newkey",
        "ec",
        "-pkeyopt",
        "ec_paramgen_curve:prime256v1",
        "-x509",
        "-nodes",
        "-days",
        "1",
        "-subj",
        "/CN=ABM isolated CI",
        "-addext",
        "basicConstraints=critical,CA:TRUE",
        "-addext",
        "keyUsage=critical,keyCertSign,cRLSign",
        "-addext",
        "subjectKeyIdentifier=hash",
        "-keyout",
        key,
        "-out",
        ca,
    )
    for node, roles in deploy.NODES.items():
        dest = root / node
        deploy.write(dest / "ci-root.crt", ca.read_text())
        req, private = dest / "site.csr", dest / "site.key"
        run(
            "openssl",
            "req",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-nodes",
            "-subj",
            "/CN=" + domains[roles[0]],
            "-keyout",
            private,
            "-out",
            req,
        )
        ext = dest / "site.ext"
        deploy.write(
            ext,
            "basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\n"
            "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n"
            "extendedKeyUsage=serverAuth\nsubjectAltName="
            + ",".join("DNS:" + domains[r] for r in roles)
            + "\n",
        )
        run(
            "openssl",
            "x509",
            "-req",
            "-in",
            req,
            "-CA",
            ca,
            "-CAkey",
            key,
            "-CAcreateserial",
            "-out",
            dest / "site.crt",
            "-days",
            "1",
            "-extfile",
            ext,
        )
        os.chmod(private, 0o444)  # Only this file is mounted, from inside a 0700 directory.


def credentials():
    return {
        "password": secrets.token_urlsafe(24),
        "otp": base64.b32encode(secrets.token_bytes(20)).decode("ascii"),
    }


def setup(auth):
    return f"""
from django.contrib.auth.models import User
from sentinel.models import Profile
from sentinel.identity import seal
user = User.objects.create_superuser(username='synthetic', password={auth["password"]!r})
Profile.objects.create(user=user, otp=seal({auth["otp"]!r}))
"""


def forwarded(client):
    return f"""
from sentinel import bridge
from sentinel.models import Rate
def recorded(address):
    return Rate.objects.filter(token=bridge.digest("frequency", "ip:" + address)).exists()
assert recorded({client!r}), "The actual client was not identified"
assert not any(recorded(s) for s in ("192.0.2.1", "192.0.2.3", "192.0.2.4"))
"""


def https_probe(root, script, job):
    run(
        "docker",
        "run",
        "--rm",
        "-i",
        "--network",
        deploy.EDGE,
        "--ip",
        CLIENT,
        "--entrypoint",
        "python",
        "--read-only",
        "--cap-drop=ALL",
        "-v",
        f"{root}/analysis/ci-root.crt:/ci-root.crt:ro",
        "-v",
        f"{deploy.REPO / script}:/probe.py:ro",
        "-e",
        "ABM_CI_ISOLATED=1",
        "-e",
        "SSL_CERT_FILE=/ci-root.crt",
        IMAGE,
        "/probe.py",
        stdin=json.dumps(job),
    )


def probe(root, auth=None):
    roles = deploy.ROLES if auth else deploy.NODES["sites"]
    urls = {r: "https://" + DOMAINS[r] for r in roles}
    https_probe(root, "deploy/probe.py", {"urls": urls, **(auth or {})})


def compose(root, node, *args, **kwargs):
    return run("docker", "compose", "-f", root / node / "compose.yaml", *args, **kwargs)


def shell(root, code, role="console"):
    compose(
        root,
        "analysis" if role == "console" else "sites",
        "exec",
        "-T",
        role,
        "python",
        "deploy/entrypoint.py",
        "python",
        "manage.py",
        "shell",
        "--verbosity",
        "0",
        stdin=code,
    )


def heartbeat(root):
    # A previous success must not mask a stale signature or a failed restart.
    shell(
        root,
        """
from sentinel.models import Setting
Setting.objects.filter(pk__in=['peer:shop', 'peer:office']).delete()
""",
    )
    for _ in range(30):
        try:
            shell(
                root,
                """
from sentinel import control
for role in ('shop', 'office'):
    item = control.status(role)
    assert item['connected'] and item['current'] == item['active'] > 0
""",
            )
            return
        except RuntimeError:
            time.sleep(1)
    raise RuntimeError("The sites did not resynchronize")


def rotation(root):
    print("Checking dual-key rollout and retirement", flush=True)
    deploy.rotate(root, "shop")

    def restart(node, role):
        compose(
            root,
            node,
            "up",
            "-d",
            "--wait",
            "--wait-timeout",
            "120",
            "--no-deps",
            "--force-recreate",
            role,
        )
        heartbeat(root)

    restart("analysis", "console")  # old key accepted
    restart("sites", "shop")  # new key accepted
    deploy.rotate(root, "shop", finish=True)
    restart("analysis", "console")  # new key only


def outage(root):
    print("Checking site availability during analyzer outage", flush=True)
    compose(root, "analysis", "stop", "console")
    probe(root)
    for role in deploy.NODES["sites"]:
        shell(
            root,
            """
import uuid
from sentinel import bridge
policy = bridge.cached()
for op, row in policy["rules"]["matrix"].items():
    result = bridge.decide({}, uuid.uuid4(), uuid.uuid4(), op)
    assert result["fallback"] and result["actual"] == row[4]
""",
            role,
        )
    compose(root, "analysis", "up", "-d", "--wait", "--wait-timeout", "120")
    heartbeat(root)


def check_pilot_config(root, end=0):
    """Refuse any non-CI bundle or restored database before opening the study."""
    expected = {
        "ABM_PUBLIC": "1",
        "ABM_PILOT_OPEN": "1" if end else "0",
        "ABM_CONTACT": deploy_pilot.CONTACT if end else "",
        "ABM_PILOT_END": str(end),
        "PGDATABASE": "abm",
        "PGHOST": "/var/run/postgresql",
        **{f"ABM_{s.upper()}_URL": "https://" + DOMAINS[s] for s in deploy.ROLES},
    }
    for node, roles in deploy.NODES.items():
        config = json.loads((root / node / "compose.yaml").read_text("utf8"))
        services = config["services"]
        private = config["networks"].get("lab") == {"external": True, "name": deploy.EDGE}
        if not private or any(service.get("ports") for service in services.values()):
            raise ValueError("An isolated Compose bundle is required")
        for role in roles:
            env = services[role]["environment"]
            if (
                services[role]["image"] != IMAGE
                or services["db-" + role].get("network_mode") != "none"
                or env.get("ABM_ROLE") != role
                or any(env.get(key) != value for key, value in expected.items())
            ):
                raise ValueError("Unexpected service profile or database")


def apply_pilot(root, node):
    compose(
        root,
        node,
        "up",
        "-d",
        "--wait",
        "--wait-timeout",
        "120",
        "--no-deps",
        "--force-recreate",
        *deploy.NODES[node],
    )


def pilot_probe(root, phase, end=0, auth=None):
    print("Checking private HTTPS participation", phase, flush=True)
    job = {"phase": phase, "end": end}
    if phase == "trial":
        job.update(auth)
    https_probe(root, "scripts/deploy_pilot.py", job)


CONFIRM_CLOSE = """
from django.conf import settings
from django.utils import timezone
from sentinel.models import Setting
from sentinel.pilot.lifecycle import GATE, LEASE
assert settings.PILOT_OPEN and settings.PILOT_END > timezone.now().timestamp()
state = Setting.objects.get(pk=GATE)
assert state.data == {'open': False, 'end': 0}
assert 0 <= (timezone.now() - state.updated).total_seconds() < LEASE
"""

CHECK_REMOVAL = """
from django.conf import settings
from django.contrib.auth.models import User
from sentinel.models import (
    Access, Delivery, Document, Event, Intent, PilotEnrollment, PilotEntry, PilotInvitation,
    PilotLabel, PilotRemoval, Profile, Purchase, Termination, Trail
)
for table in (Delivery, Event, Intent, PilotEntry, PilotEnrollment, PilotRemoval,
              PilotInvitation, PilotLabel, Termination):
    assert not table.objects.exists(), table.__name__
if settings.ROLE != "console":
    for table in (Access, Document, Profile, Purchase, Trail, User):
        assert not table.objects.exists(), table.__name__
"""


def pilot_round(root, auth, fresh_after):
    # This runs exactly once, before the backup exercise. A Compose restart alone
    # would keep the old environment. Only recreate services on the affected node.
    check_pilot_config(root)
    pilot_probe(root, "closed")
    end = int(time.time()) + 900
    try:
        deploy.pilot(root, deploy_pilot.CONTACT, end)
        check_pilot_config(root, end)
        apply_pilot(root, "analysis")
        pilot_probe(root, "opening", end)
        apply_pilot(root, "sites")
        heartbeat(root)
        time.sleep(max(0, fresh_after - time.monotonic()))
        pilot_probe(root, "trial", end, auth)
        for role in deploy.ROLES:
            shell(root, CHECK_REMOVAL, role)
    finally:
        # On failure main tears down both disposable projects and their volumes.
        deploy.pilot(root)
    check_pilot_config(root)
    apply_pilot(root, "analysis")
    heartbeat(root)
    pilot_probe(root, "closing", end)
    for role in deploy.NODES["sites"]:
        # Prove a new signed close was received, not just a timeout of the old lease.
        shell(root, CONFIRM_CLOSE, role)
    apply_pilot(root, "sites")
    heartbeat(root)
    pilot_probe(root, "closed")


# This fixture stays on the disposable CI runner. No user passwords, tokens or
# identifiers are written to the console. App processes are stopped during the dump.
RESTORE_IMPORTS = """
import time
from datetime import timedelta
from uuid import uuid4
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.utils import timezone
from sentinel.models import (
    Access, Delivery, Document, Event, Intent, PilotEnrollment, PilotEntry, PilotInvitation,
    PilotLabel, PilotRemoval, Policy, Profile, Purchase, Rate, Research, Setting, Termination, Trail
)
"""

SEED_RESTORE = (
    RESTORE_IMPORTS
    + """
later = timezone.now() + timedelta(hours=2)
site = 'shop' if settings.ROLE == 'console' else settings.ROLE
regular = User.objects.create_user(username='ordinary', password=ordinary_password)
ordinary = Profile.objects.create(user=regular)
student = User.objects.create_user(username='study')
profile = Profile.objects.create(user=student, group='A', confirmed_at=timezone.now())
access = Access.objects.create(user=student, expires=later, device='synthetic')
Access.objects.create(user=regular, expires=later, device='synthetic')
Intent.objects.create(key=uuid4(), binding='test', user=regular, ticket={}, expires=later)
Session.objects.create(session_key='synthetic-session', session_data='-', expire_date=later)
for person in [regular, student]:
    Document.objects.create(author=person, title='Fixture', body='Local only')
    Purchase.objects.create(buyer=person, total=100, items=[], location='sample')
    Delivery.objects.create(subject=person.identity.subject, data={})
Rate.objects.get_or_create(token='synthetic')
Termination.objects.create(site=site, sid=access.sid)
run = Research.objects.create(seed=8601, result={})
inv = PilotInvitation.objects.create(
    research=run, group='A', digest='f'*64, study_end=int(later.timestamp()), expires=later
)
PilotEnrollment.objects.create(invitation=inv, site=site, subject=profile.subject)
PilotRemoval.objects.create(site=site, subject=uuid4())
base = dict(site=site, op='login', at=timezone.now(), evaluation={}, decision='allow', rule=1)
def observation(group):
    return dict(group=group, os='Linux', device='desktop', browser='Firefox', region=None,
                simulated=True, valid=True, failures=0, at=base['at'].isoformat())
entry = Event.objects.create(
    **base, eid=uuid4(), sid=access.sid, observation=observation('A'), subject=profile.subject
)
PilotEntry.objects.create(profile=profile, eid=entry.eid, op=entry.op, at=entry.at, pending=True)
PilotLabel.objects.create(event=entry, source='task', revision=1)
# A lost binding must not make the event look ordinary.
Event.objects.create(**base, eid=uuid4(), sid=uuid4(), observation=observation('B'), subject=uuid4())
for state in ['waiting', 'verified']:
    Event.objects.create(**base, eid=uuid4(), sid=uuid4(), observation=observation(''),
                         subject=ordinary.subject, outcome=state)
Trail.objects.create(actor=str(profile.subject), verb='study-action')
Trail.objects.create(actor='operator', verb='study-review', ref=str(entry.eid), site=site)
Trail.objects.create(actor='operator', verb='study-stop', ref=str(access.sid), site=site)
Trail.objects.create(actor=str(ordinary.subject), verb='ordinary-action')
Setting.objects.update_or_create(name='peer:'+site, defaults={'data': {'sessions': [{}]}})
Setting.objects.update_or_create(name='pilot:console', defaults={'data': {'open': True}})
Setting.objects.update_or_create(name='policy', defaults={'data': {'signed': 'stale'}})
Setting.objects.create(name='purged:'+'a'*64)
"""
)

CHECK_RESTORE = (
    RESTORE_IMPORTS
    + """
assert settings.PUBLIC and not settings.PILOT_OPEN and settings.PILOT_END == 0 and not settings.CONTACT
assert not User.objects.filter(username='study').exists()
regular = User.objects.get(username='ordinary')
assert Document.objects.get().author == regular
assert Purchase.objects.get().buyer == regular
assert Research.objects.filter(seed=8601).exists()
assert not Trail.objects.filter(verb__startswith='study-').exists()
assert Trail.objects.filter(verb='ordinary-action').exists()
assert set(Event.objects.values_list('outcome', flat=True)) == {'verified', 'expired'}
assert Event.objects.count() == 2 and not Event.objects.exclude(subject=regular.identity.subject).exists()
assert Setting.objects.filter(name='purged:'+'a'*64).exists()
assert not Setting.objects.exclude(name='initialized').exclude(name__startswith='purged:').exists()
for table in (Session, Access, Intent, Termination, Delivery, Rate, PilotEntry, PilotEnrollment,
              PilotRemoval, PilotInvitation, PilotLabel):
    assert not table.objects.exists(), table.__name__
if settings.ROLE == 'console':
    assert Policy.objects.filter(site='shop').exists()
    assert User.objects.get(username='synthetic').identity.last_step > 0
"""
)


CHECK_ORDINARY = """
import json
from urllib.parse import urlsplit
from uuid import uuid4
from django.conf import settings
from django.test import Client
site = settings.ROLE
origin = settings.ORIGINS[site]
client = Client(HTTP_HOST=urlsplit(origin).netloc, enforce_csrf_checks=True)

def get(path):
    rsp = client.get('/api/' + path, secure=True)
    assert rsp.status_code == 200
    return rsp.json()

def post(path, **data):
    csrf = get('state')['csrf']
    rsp = client.post('/api/' + path, {'id': str(uuid4()), **data}, secure=True,
        content_type='application/json', HTTP_X_CSRFTOKEN=csrf, HTTP_ORIGIN=origin)
    assert rsp.status_code == 200
    return rsp.json()

assert not get('state')['pilot']['open']
login = post('login', username='ordinary', password=ordinary_password)
assert not login['fallback'] and not get('state')['user']['study']
if site == 'shop':
    read = post('resource', kind='history')
    assert read['orders'][0]['total'] == 100
else:
    doc = next(d for d in get('account')['documents'] if d['personal'])
    read = post('resource', kind='open', ref=doc['ref'])
    assert read['document']['body'] == 'Local only'
assert not read['fallback']
post('logout')
assert not get('state')['user']
"""


def snapshot_shell(root, node, role, name, code):
    compose(
        root,
        node,
        "run",
        "--rm",
        "-T",
        "--no-deps",
        "-e",
        "PGDATABASE=" + name,
        role,
        "python",
        "manage.py",
        "shell",
        "--verbosity",
        "0",
        stdin=code,
    )


def round_trip(root, auth):
    passwords = {role: secrets.token_urlsafe(24) for role in deploy.ROLES}
    identity = root / "identity"
    run("age-keygen", "-o", identity)
    recipient = run("age-keygen", "-y", identity, capture=True)
    for node, roles in deploy.NODES.items():
        compose(root, node, "stop", "edge", *roles)
    for node, roles in deploy.NODES.items():
        directory = root / node
        manifest = directory / "compose.yaml"
        config = json.loads(manifest.read_text("utf8"))
        for role in roles:
            print("Backup, quarantine and restore", role, flush=True)
            seed = f"ordinary_password = {passwords[role]!r}\n" + SEED_RESTORE
            snapshot_shell(root, node, role, "abm", seed)
            archive = deploy_backup.save(directory, role, IMAGE, root, recipient)
            name = deploy_backup.restore(directory, role, IMAGE, archive, identity)
            if role == "console":
                # The restored MFA state closes every TOTP step in the old window.
                fresh_after = time.monotonic() + 61
            snapshot_shell(root, node, role, name, CHECK_RESTORE)
            snapshot_shell(
                root,
                node,
                role,
                "abm",
                RESTORE_IMPORTS
                + "assert PilotInvitation.objects.exists() and User.objects.filter(username='study').exists()",
            )
            # CI only. No live database is renamed or overwritten during this check.
            config["services"][role]["environment"]["PGDATABASE"] = name
        deploy.write(manifest, config, 0o600)
    print("Restarting all services on clean copies", flush=True)
    for node in ("analysis", "sites"):
        compose(root, node, "up", "-d", "--wait", "--wait-timeout", "180")
    heartbeat(root)
    for role in deploy.NODES["sites"]:
        shell(root, f"ordinary_password = {passwords[role]!r}\n" + CHECK_ORDINARY, role)
    time.sleep(max(0, fresh_after - time.monotonic()))
    probe(root, auth)


def exercise(root):
    for node, roles in deploy.NODES.items():
        print("Checking", node, "and starting its private databases", flush=True)
        compose(root, node, "config", "-q")
        compose(
            root, node, "up", "-d", "--wait", "--wait-timeout", "180", *("db-" + s for s in roles)
        )
        for role in roles:
            print("Migrating", role, flush=True)
            compose(
                root,
                node,
                "run",
                "--rm",
                "-T",
                "--no-deps",
                role,
                "python",
                "manage.py",
                "migrate",
                "--noinput",
            )
    for node in ("analysis", "sites"):
        print("Checking application health", node, flush=True)
        compose(root, node, "up", "-d", "--wait", "--wait-timeout", "180")
    print("Checking HTTPS, operator MFA, signed heartbeats and trusted proxy", flush=True)
    auth = credentials()
    shell(root, setup(auth))
    probe(root, auth)
    fresh_after = time.monotonic() + 31
    shell(root, forwarded(CLIENT))
    rotation(root)
    outage(root)
    pilot_round(root, auth, fresh_after)
    round_trip(root, auth)
    print("Server checks passed", flush=True)


def main():
    if not (sys.platform == "linux" and os.getenv("GITHUB_ACTIONS") == "true"):
        raise SystemExit("Use only on a disposable GitHub-hosted Linux runner")
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as tmp:
        root = deploy.generate(Path(tmp) / "nodes", DOMAINS, IMAGE, isolated=True)
        certificates(root, DOMAINS)
        run("docker", "network", "create", "--internal", "--subnet", "172.29.246.0/24", deploy.EDGE)
        try:
            exercise(root)
        finally:
            # Only these two ephemeral CI projects are removed, never a deployment.
            for node in deploy.NODES:
                compose(root, node, "down", "-v", "--remove-orphans", check=False)
            run("docker", "network", "rm", deploy.EDGE, check=False)


if __name__ == "__main__":
    main()
