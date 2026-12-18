"""A successful console response can precede both sites receiving their replies."""

import sqlite3
from contextlib import closing

import pytest

from scripts import pilot_check


@pytest.mark.parametrize("role", ("shop", "office", "console"))
def test_notice_must_leave_the_local_outbox_after_console_confirmation(tmp_path, role):
    for node in ("console", "shop", "office"):
        with closing(sqlite3.connect(tmp_path / f"{node}.sqlite3")) as db, db:
            db.execute("CREATE TABLE sentinel_pilotremoval (id integer primary key)")
            if node == role:
                db.execute("INSERT INTO sentinel_pilotremoval VALUES (1)")
    assert not pilot_check.removals_delivered(tmp_path)
    with closing(sqlite3.connect(tmp_path / f"{role}.sqlite3")) as db, db:
        # The probe itself did not acknowledge or discard the record.
        assert db.execute("SELECT id FROM sentinel_pilotremoval").fetchall() == [(1,)]
        db.execute("DELETE FROM sentinel_pilotremoval")
    assert pilot_check.removals_delivered(tmp_path)


def test_missing_storage_does_not_count_as_erasure(tmp_path):
    with pytest.raises(sqlite3.OperationalError):
        pilot_check.removals_delivered(tmp_path)
    assert not list(tmp_path.iterdir())
