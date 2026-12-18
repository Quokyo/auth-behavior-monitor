"""Example hooks for a site's own server. No network activity at import time."""

from .abm_client import Client, Decision, Unavailable


def connect():
    """Run once in the service that owns the site integration."""
    return Client.from_env()


def refresh(client: Client, *, revoke, closed=(), sessions=(), count=None):
    """Call every five seconds. Persist the returned IDs for the next acknowledgement."""
    pending = client.sync(closed=closed, sessions=sessions, count=count)
    for sid in pending:
        # The callback must succeed idempotently or raise. Never acknowledge a failed revocation.
        revoke(sid)
    return pending


def check_login(
    client: Client, *, subject: str, sid: str, identity_ok: bool, remote_addr: str, failures: int
) -> Decision:
    """Call AFTER local verification. The site still enforces access control and MFA."""
    event = client.event(
        subject=subject,
        sid=sid,
        op="login",
        valid=identity_ok,
        remote_addr=remote_addr,
        failures=failures,
    )
    try:
        return client.assess(event)
    except Unavailable:
        return client.reserve(event)
    # ProtocolError is deliberately propagated. Do not start a session if verification fails.
