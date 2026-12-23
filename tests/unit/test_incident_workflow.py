"""Unit checks plus opt-in integration replay on a disposable migrated database."""

import os
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from core.auth.permissions import builtin_reader
from core.cases import incident_workflow as ir
from core.cases.agent_closure import clear_http_actor, note_http_actor
from core.cases.case_records_service import readable_case
from core.cases.case_workflow_service import CaseWorkflowService
from core.cases.closure import ClosureCategory
from core.exceptions import NotFoundError
from core.response.approval_service import (
    _incident_needs_person,
    _prepare_incident_proposal,
)
from core.storage.models import ApprovalAction, Case, User
from core.time import utcnow
from scripts.seed_incident_workflow import SOURCE, demo_engine, replay


def fixture_act(**params):
    return SimpleNamespace(
        action_id="a",
        action_type="isolate_host",
        target="LAB-WS-07",
        title="Test isolation",
        approved_by="operator",
        execution_result={
            "state": "requested",
            "answer": {"ticket": "queue-1"},
        },
        status="executed",
        executed_at=utcnow(),
        parameters=params,
    )


def test_request_receipt_does_not_confirm_containment():
    result = ir._act_view(fixture_act(), True, None, None, {}, True, utcnow())
    assert result["status"] == "requested"
    assert result["receipt"] == {"ticket": "queue-1"}


def test_close_projection_distinguishes_remaining_expiring_and_undo():
    def preview(act, last_case):
        return ir._act_view(act, last_case, None, None, {}, True, utcnow())[
            "disposition"
        ]

    no_end = fixture_act()
    timed = fixture_act(until="2099-01-01T00:00:00Z")
    for act in (no_end, timed):
        act.execution_result = {"state": "contained", "read": {"isolation": "enabled"}}
    assert preview(no_end, True) == "no_automatic_undo"
    assert preview(timed, False) == "expires_at_deadline"
    assert preview(timed, True) == "undo_on_close"


@pytest.fixture
def db(monkeypatch):
    url = os.getenv("VIGIL_INCIDENT_TEST_DATABASE_URL")
    if not url:
        pytest.skip(
            "Set VIGIL_INCIDENT_TEST_DATABASE_URL to a migrated disposable local demo DB"
        )
    engine = demo_engine(url)
    # The normal callback would connect to the ambient app DB after commit.
    monkeypatch.setattr("core.response.ceiling.drop_after_commit", lambda session: None)
    with Session(engine) as session:
        yield session
        session.rollback()
    engine.dispose()


def test_happy_path_closure_records_undo_before_any_release(db):
    with builtin_reader():
        case, current, requested, _ = replay(db, "test-ir-happy", degraded=False)
        assert requested["containments"][0]["status"] == "requested"
        assert current["ownership"]["by"] == "demo-ir-lead"
        assert current["recovery_verified"] and current["closed"]
        assert current["sla"]["resolution_completed"]
        assert current["checks"]["service"]["by"] != current["checks"]["soc"]["by"]
        assert current["handoff"]["accepted"]["by"] == "demo-ir-next"
        assert current["close_review"]["follow_ups"][0]["owner"] == "demo-ir-next"
        assert (
            current["close_review"]["containment"][0]["disposition"] == "undo_on_close"
        )
        stored = db.get(ApprovalAction, "test-ir-happy-isolate")
        assert stored.parameters["ended"] == "case closed"
        assert (
            stored.execution_result["state"] == "contained"
        )  # still in force until vendor undo
        assert current["containments"][0]["disposition"] == "already_due"
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM audit_trail WHERE payload->>'case_id' = :cid AND payload->>'action' = 'case.incident'"
                ),
                {"cid": case.case_id},
            )
            >= 10
        )


def test_degraded_path_cannot_pass_without_telemetry_or_close(db):
    with builtin_reader():
        case, current, requested, command = replay(
            db, "test-ir-degraded", degraded=True
        )
        assert requested["ownership_overdue"] and not requested.get("ownership")
        assert requested["containments"][0]["status"] == "requested"
        assert any(
            b["reason"] == "Ownership acknowledgment overdue"
            and b["owner"] == "demo-ir-backup"
            for b in requested["blockers"]
        )
        assert current["lead"]["name"] == "demo-ir-lead"
        assert current["ownership"]["by"] == "demo-ir-backup"
        assert current["escalation"]["delivery"] == "delivered"
        assert current["containments"][0]["status"] == "requested"
        assert not current["recovery_verified"] and not current["closed"]
        blocker = next(b for b in current["blockers"] if "unavailable" in b["reason"])
        assert (
            SOURCE in blocker["reason"]
            and blocker["owner"] == "demo-ir-soc"
            and blocker["due"]
        )
        evidence = current["checks"]["soc"]["evidence"]
        with pytest.raises(
            ir.IncidentRefused, match="Required telemetry not reporting"
        ):
            command(
                "soc",
                50,
                "check",
                role="soc",
                result="pass",
                evidence=evidence,
                observation="No source data",
                reporting=[],
                no_recurrence=True,
            )
        with pytest.raises(ir.IncidentRefused, match="prior observation window"):
            command(
                "soc",
                50,
                "check",
                role="soc",
                result="pass",
                evidence=evidence,
                observation="No source data",
                reporting=[SOURCE],
                no_recurrence=True,
            )
        with pytest.raises(ir.IncidentRefused, match="Recovery not verified"):
            command(
                "backup",
                51,
                "close",
                reviewed=current["review_token"],
                decision="Close",
                final_impact="None",
                evidence=evidence,
            )
        with pytest.raises(ir.IncidentRefused, match="Other close paths"):
            CaseWorkflowService().close_case(
                db,
                case.case_id,
                closure_category=ClosureCategory.RESOLVED,
                closed_by="agent",
                by_model=True,
            )
        assert case.status == "open"
        assert not db.get(ApprovalAction, "test-ir-degraded-isolate").parameters.get(
            "ended"
        )


def test_review_must_still_match_containment_at_close(db):
    with builtin_reader():
        case, current, _, command = replay(
            db, "test-ir-stale", degraded=False, close=False
        )
        assert not current["blockers"]
        with pytest.raises(ir.IncidentRefused, match="Only the named"):
            command("service", 47, "accept_handoff")
        act = db.get(ApprovalAction, "test-ir-stale-isolate")
        act.execution_result = {
            **act.execution_result,
            "read": {"mock": True, "status": "isolated", "receipt": "new"},
        }
        with pytest.raises(ir.IncidentRefused, match="Refresh and review"):
            command(
                "lead",
                47,
                "close",
                reviewed=current["review_token"],
                decision="Close",
                final_impact="None",
                evidence=current["handoff"]["evidence"],
            )
        assert case.status == "open"
        fresh = ir.view(db, case)
        closed = command(
            "lead",
            48,
            "close",
            reviewed=fresh["review_token"],
            decision="Close",
            final_impact="Lab only",
            evidence=fresh["handoff"]["evidence"],
        )
        assert (
            closed["close_review"]["containment"][0]["disposition"] == "undo_on_close"
        )


def test_incident_proposals_cannot_be_auto_approved(db):
    with builtin_reader():
        case, _, _, _ = replay(db, "test-ir-human-only", degraded=True)
        row = ApprovalAction(
            action_id="new-act",
            action_type="isolate_host",
            target="LAB-WS-07",
            title="New proposal",
            description="mock only",
            reason="demo",
            created_by="agent",
            status="approved",
            requires_approval=False,
            parameters={"case_id": case.case_id},
        )
        _prepare_incident_proposal(db, row)
        assert row.status == "pending" and row.requires_approval
        assert _incident_needs_person(db, row, "system")
        for via in ("bearer", "cookie"):
            note_http_actor(
                username="demo-ir-lead",
                principal_id="demo-ir-lead",
                via=via,
                person=True,
            )
            try:
                assert _incident_needs_person(db, row, "demo-ir-lead") == (
                    via != "cookie"
                )
            finally:
                clear_http_actor()


def test_restricted_case_and_shared_approval_are_not_exposed(db):
    with builtin_reader():
        case, _, _, _ = replay(db, "test-ir-restricted", degraded=False, close=False)
        reader = db.get(User, "demo-ir-soc")
        secret = Case(
            case_id="test-ir-other",
            team_id=case.team_id,
            status="open",
            title="Hidden",
            reader_principal_ids=["demo-ir-lead"],
        )
        db.add(secret)
        db.flush()
        act = db.get(ApprovalAction, "test-ir-restricted-isolate")
        act.parameters = {**act.parameters, "case_ids": [case.case_id, secret.case_id]}
        db.flush()
    note_http_actor(
        username=reader.username,
        principal_id=reader.principal_id,
        via="cookie",
        person=True,
    )
    try:
        assert ir.view(db, readable_case(db, case.case_id))["containments"] == [
            {"status": "restricted"}
        ]
        case.reader_principal_ids = ["demo-ir-lead"]
        with pytest.raises(NotFoundError):
            readable_case(db, case.case_id)
    finally:
        clear_http_actor()
