"""SSO refusal ordering, with an opt-in PostgreSQL audit transaction check."""

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from core.auth import sso_settings, trail_events
from core.storage import unit_of_work as db
from services.api.routers import sso


def test_prohibited_secret_write_does_not_lock_settings(monkeypatch):
    read = Mock(
        return_value=(
            sso_settings.Stored(sso_settings.SsoSettings(), 0, None, None),
            False,
        )
    )
    refused = Mock()
    set_secret = Mock()
    monkeypatch.setattr(sso_settings, "read_row", read)
    monkeypatch.setattr(trail_events, "refused", refused)
    monkeypatch.setattr(sso, "set_secret", set_secret)
    monkeypatch.setenv("VIGIL_DIR_EPHEMERAL", "1")
    session = Mock()

    with pytest.raises(HTTPException) as raised:
        _save(session)

    assert raised.value.status_code == 500
    assert raised.value.detail == sso.SECRET_WRITE_REFUSED_DETAIL
    read.assert_called_once_with(session, lock=False)
    session.get.assert_not_called()
    set_secret.assert_not_called()
    refused.assert_called_once()
    assert refused.call_args.args == ("sso_settings.refused",)
    assert refused.call_args.kwargs["client_secret_changed"] is True
    assert "test-secret" not in str(refused.call_args)


def _save(session):
    return sso.put_sso_settings(
        sso.SsoSettingsIn(client_secret=SecretStr("test-secret")),
        request=Mock(),
        response=Response(),
        session=session,
        user=SimpleNamespace(user_id="test-user", principal_id="test-principal"),
        if_match='"0"',
    )


@pytest.fixture
def trail_db(monkeypatch):
    url = os.environ.get("VIGIL_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("set VIGIL_TEST_POSTGRES_URL to a test server with CREATEDB")
    dsn = make_url(url)
    if dsn.drivername == "postgresql":
        dsn = dsn.set(drivername="postgresql+psycopg2")
    admin = create_engine(dsn, isolation_level="AUTOCOMMIT")
    name = f"vigil_test_{uuid4().hex}"
    with admin.connect() as conn:
        conn.exec_driver_sql(f"CREATE DATABASE {name}")
    engine = create_engine(
        admin.url.set(database=name),
        connect_args={"options": "-c lock_timeout=1s -c statement_timeout=5s"},
    )
    try:
        with engine.begin() as conn:
            sso.Role.__table__.create(conn)
            sso.SystemConfig.__table__.create(conn)
            conn.execute(
                sso.Role.__table__.insert().values(
                    role_id=sso_settings.DEFAULT_ROLE, name="Viewer", description="Test"
                )
            )
            migrations = Path(__file__).resolve().parents[2] / "core/upgrade/versions"
            baseline = (migrations / "0001_baseline.sql").read_text()
            agent_event_hash = baseline.split(
                "CREATE FUNCTION public.agent_event_hash", 1
            )[1]
            conn.exec_driver_sql(
                "CREATE FUNCTION public.agent_event_hash"
                + agent_event_hash.split("$$;", 1)[0]
                + "$$;"
            )
            audit = (migrations / "0002_audit_trail.sql").read_text()
            conn.exec_driver_sql(audit.split("-- The only delete:", 1)[0])

        monkeypatch.setattr(db, "get_db_session", lambda: Session(engine))
        # The fixture installs the trail and trigger, not the full app schema.
        monkeypatch.setattr(trail_events, "ready", lambda session=None: True)
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.exec_driver_sql(f"DROP DATABASE {name}")
        admin.dispose()


@pytest.mark.database
def test_late_secret_failure_rolls_back_then_audits_refusal(monkeypatch, trail_db):
    monkeypatch.delenv("VIGIL_DIR_EPHEMERAL", raising=False)
    monkeypatch.setattr(sso, "_can_assign_role", lambda *_: True)
    monkeypatch.setattr(sso, "set_secret", Mock(return_value=False))

    with pytest.raises(HTTPException) as raised:
        with db.unit_of_work() as session:
            _save(session)

    assert raised.value.status_code == 500
    assert raised.value.detail == "The client secret was not saved"
    with Session(trail_db) as session:
        assert session.get(sso.SystemConfig, sso_settings.KEY) is None
        actions = text("SELECT payload->>'action' FROM public.audit_trail ORDER BY seq")
        assert session.scalars(actions).all() == ["sso_settings.refused"]
        trail_events.record(session, "test.next_write")
        assert session.scalars(actions).all() == [
            "sso_settings.refused",
            "test.next_write",
        ]
