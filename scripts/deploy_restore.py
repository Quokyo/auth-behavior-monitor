"""PostgreSQL-only restore quarantine. Commands execute inside the networkless DB container."""

import re

if __package__:
    from .deploy import ROLES, require
else:
    from deploy import ROLES, require

# Audit new migrations before extending the list. Older public deployments started at 0004.
MIGRATIONS = (
    "0001_initial",
    "0002_intents",
    "0003_training_resources",
    "0004_allow_encrypted_otp",
    "0005_reproducible_research",
    "0006_voluntary_pilot",
)
BASE = (
    "access",
    "delivery",
    "document",
    "event",
    "intent",
    "policy",
    "profile",
    "purchase",
    "rate",
    "research",
    "setting",
    "termination",
    "trail",
)
PILOT = ("pilotenrollment", "pilotentry", "pilotinvitation", "pilotlabel", "pilotremoval")
CLEAN = b"abm-clean-v1"


def check_name(name):
    require(
        isinstance(name, str) and re.fullmatch(r"abm_pending_[0-9a-f]{16}", name),
        "Очистка разрешена только в новой временной базе.",
    )


def prepare(name):
    check_name(name)
    return f"REVOKE ALL ON DATABASE {name} FROM PUBLIC; ALTER DATABASE {name} CONNECTION LIMIT 1;"


def quarantine(name):
    check_name(name)
    return f"ALTER DATABASE {name} ALLOW_CONNECTIONS false;"


def publish(name):
    check_name(name)
    target = name.replace("abm_pending_", "abm_restore_")
    return target, (
        f"ALTER DATABASE {name} RENAME TO {target}; ALTER DATABASE {target} CONNECTION LIMIT -1;"
    )


def cleanup(name, role):
    """Run in one transaction as abm_app. Never open a connection to a live application."""
    check_name(name)
    require(role in ROLES, "Неизвестная служба.")
    migrations = ", ".join(f"'{m}'" for m in MIGRATIONS)
    base = ", ".join(f"'sentinel_{t}'" for t in BASE)
    pilot = ", ".join(f"'sentinel_{t}'" for t in PILOT)
    return f"""
SET LOCAL search_path = pg_catalog, public;
SET LOCAL row_security = off;
SET LOCAL lock_timeout = '10s';

DO $restore$
DECLARE
    revisions text[];
    expected text[] := ARRAY[{migrations}];
    tables text[] := ARRAY[{base}];
    with_pilot boolean;
BEGIN
    IF current_database() <> '{name}' OR current_user <> 'abm_app'
        OR (SELECT datconnlimit FROM pg_database WHERE datname=current_database()) <> 1
        OR EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname=current_database()
                    AND backend_type='client backend' AND pid<>pg_backend_pid())
        OR (SELECT array_agg(role) FROM public.abm_node_marker) IS DISTINCT FROM ARRAY['{role}']
    THEN RAISE EXCEPTION 'Unexpected restore target'; END IF;

    SELECT array_agg(name::text ORDER BY name) INTO revisions
      FROM public.django_migrations WHERE app='sentinel';
    IF revisions IS NULL OR cardinality(revisions) NOT IN (4, 5, 6)
        OR revisions IS DISTINCT FROM expected[1:cardinality(revisions)]
    THEN RAISE EXCEPTION 'Unrecognized application migrations'; END IF;
    with_pilot := cardinality(revisions) = 6;
    IF with_pilot THEN tables := tables || ARRAY[{pilot}]; END IF;
    IF (SELECT count(*) FROM pg_tables WHERE schemaname='public'
        AND tablename::text=ANY(tables)) <> cardinality(tables)
        OR EXISTS (SELECT 1 FROM pg_tables WHERE schemaname='public'
                   AND left(tablename, 9)='sentinel_' AND tablename::text<>ALL(tables))
    THEN RAISE EXCEPTION 'Unexpected application tables'; END IF;

    REVOKE CREATE ON SCHEMA public FROM PUBLIC;

    -- Retain ordinary accounts even on pre-pilot installations. A partially
    -- restored or unlinked study record must still identify its other rows.
    CREATE TEMP TABLE removed (site text, subject uuid, PRIMARY KEY (site,subject))
      ON COMMIT DROP;
    INSERT INTO removed
        SELECT '{role}', p.subject FROM sentinel_profile p
          WHERE p."group"<>'' OR p.participant<>'' OR p.confirmed_at IS NOT NULL
            OR p.extra ?| ARRAY['pilot_end','pilot_public','consent_version']
        UNION SELECT site, subject FROM sentinel_event
          WHERE coalesce(observation->>'group','')<>'' OR evaluation ? 'pilot_alert'
        UNION SELECT '{role}', subject FROM sentinel_delivery
          WHERE subject IS NOT NULL AND coalesce(data->'body'->'event'->>'group','')<>''
        UNION SELECT '{role}', p.subject FROM sentinel_intent i
          JOIN sentinel_profile p USING (user_id) WHERE coalesce(i.ticket->'event'->>'group','')<>'';

    CREATE TEMP TABLE removed_refs (ref text PRIMARY KEY) ON COMMIT DROP;
    IF with_pilot THEN
        INSERT INTO removed
            SELECT site, subject FROM sentinel_pilotenrollment
            UNION SELECT site, subject FROM sentinel_pilotremoval
            UNION SELECT '{role}', p.subject FROM sentinel_pilotentry pe
              JOIN sentinel_profile p ON p.id=pe.profile_id
            UNION SELECT e.site, e.subject FROM sentinel_pilotlabel pl
              JOIN sentinel_event e ON e.id=pl.event_id
            ON CONFLICT DO NOTHING;
        INSERT INTO removed_refs
            SELECT id::text FROM sentinel_pilotinvitation
            UNION SELECT eid::text FROM sentinel_pilotentry;
        DELETE FROM sentinel_pilotlabel;
        DELETE FROM sentinel_pilotentry;
        DELETE FROM sentinel_pilotenrollment;
        DELETE FROM sentinel_pilotinvitation;
        DELETE FROM sentinel_pilotremoval;
        IF EXISTS (SELECT 1 FROM sentinel_pilotlabel)
           OR EXISTS (SELECT 1 FROM sentinel_pilotentry)
           OR EXISTS (SELECT 1 FROM sentinel_pilotenrollment)
           OR EXISTS (SELECT 1 FROM sentinel_pilotinvitation)
           OR EXISTS (SELECT 1 FROM sentinel_pilotremoval)
        THEN RAISE EXCEPTION 'Study cleanup failed'; END IF;
    END IF;

    CREATE TEMP TABLE removed_users ON COMMIT DROP AS
      SELECT p.user_id FROM sentinel_profile p JOIN removed r USING (subject)
      WHERE r.site='{role}';
    INSERT INTO removed_refs
        SELECT subject::text FROM removed
        UNION SELECT e.eid::text FROM sentinel_event e JOIN removed USING (site,subject)
        UNION SELECT e.sid::text FROM sentinel_event e JOIN removed USING (site,subject)
        UNION SELECT a.sid::text FROM sentinel_access a JOIN removed_users USING (user_id)
        UNION SELECT sid::text FROM sentinel_termination
        ON CONFLICT DO NOTHING;

    -- All sessions, proof attempts, old callbacks, queue entries and policy caches
    -- expire together. Nothing from this copy may be sent to a different node.
    DELETE FROM django_session;
    DELETE FROM sentinel_access;
    DELETE FROM sentinel_intent;
    DELETE FROM sentinel_termination;
    DELETE FROM sentinel_delivery;
    DELETE FROM sentinel_rate;
    DELETE FROM sentinel_setting WHERE name<>'initialized' AND name NOT LIKE 'purged:%';
    DELETE FROM sentinel_trail
        WHERE actor IN (SELECT ref FROM removed_refs) OR ref IN (SELECT ref FROM removed_refs);
    DELETE FROM sentinel_event e USING removed r WHERE (e.site,e.subject)=(r.site,r.subject);
    UPDATE sentinel_event SET outcome='expired', trusted=false WHERE outcome IN ('pending','waiting');

    -- Django cascades are application-side. Remove children before their parent.
    DELETE FROM sentinel_purchase WHERE buyer_id IN (SELECT user_id FROM removed_users);
    DELETE FROM sentinel_document WHERE author_id IN (SELECT user_id FROM removed_users);
    DELETE FROM auth_user_groups WHERE user_id IN (SELECT user_id FROM removed_users);
    DELETE FROM auth_user_user_permissions WHERE user_id IN (SELECT user_id FROM removed_users);
    DELETE FROM sentinel_profile WHERE user_id IN (SELECT user_id FROM removed_users);
    DELETE FROM auth_user WHERE id IN (SELECT user_id FROM removed_users);

    -- A snapshot can predate a TOTP that has already been consumed. Block the
    -- entire current verification window, including one future clock step.
    UPDATE sentinel_profile SET last_step=greatest(last_step,
        floor(extract(epoch FROM clock_timestamp()) / 30)::bigint + 1) WHERE otp<>'';

    IF EXISTS (SELECT 1 FROM auth_user WHERE id IN (SELECT user_id FROM removed_users))
        OR EXISTS (SELECT 1 FROM sentinel_event JOIN removed USING (site,subject))
        OR EXISTS (SELECT 1 FROM sentinel_trail WHERE actor IN (SELECT ref FROM removed_refs)
                    OR ref IN (SELECT ref FROM removed_refs))
        OR EXISTS (SELECT 1 FROM sentinel_event WHERE outcome IN ('pending','waiting'))
        OR EXISTS (SELECT 1 FROM django_session) OR EXISTS (SELECT 1 FROM sentinel_access)
        OR EXISTS (SELECT 1 FROM sentinel_intent) OR EXISTS (SELECT 1 FROM sentinel_termination)
        OR EXISTS (SELECT 1 FROM sentinel_delivery) OR EXISTS (SELECT 1 FROM sentinel_rate)
        OR EXISTS (SELECT 1 FROM sentinel_setting WHERE name<>'initialized'
                   AND name NOT LIKE 'purged:%')
    THEN RAISE EXCEPTION 'Restore cleanup failed'; END IF;
END
$restore$;
SELECT '{CLEAN.decode("ascii")}';
"""
