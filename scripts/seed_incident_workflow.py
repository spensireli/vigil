"""Seed two views of one fictional test-workstation incident; no connector client.

Run as a module against a freshly migrated, disposable local DB. See
`docs/incident-workflow-demo.md`. The same replay drives the integration tests.
"""

import argparse
from datetime import timedelta
from unittest.mock import patch

from pydantic import TypeAdapter
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from core.auth.permissions import builtin_reader
from core.cases import case_trail, incident_workflow as ir
from core.cases.agent_closure import clear_http_actor, note_http_actor
from core.cases.case_evidence_service import CaseEvidenceService
from core.cases.case_sla_service import CaseSLAService
from core.cases.incident_commands import IncidentCommand
from core.storage.models import (
    ApprovalAction,
    Case,
    Finding,
    Principal,
    Team,
    TeamMembership,
    User,
)
from core.time import utcnow

HAPPY = "demo-ir-workstation-happy"
DEGRADED = "demo-ir-workstation-degraded"
PEOPLE = ("lead", "backup", "service", "soc", "next")
SOURCE = "Lab endpoint heartbeat"
COMMAND = TypeAdapter(IncidentCommand)


def demo_engine(url):
    dsn = make_url(url)
    if (
        dsn.host not in ("localhost", "127.0.0.1", "::1")
        or dsn.database != "vigil_incident_demo"
        or dsn.query
        or dsn.get_backend_name() != "postgresql"
    ):
        raise ValueError(
            "Use a disposable local PostgreSQL database named vigil_incident_demo (no URL options)."
        )
    return create_engine(dsn)


def actors(session):
    team = session.get(Team, "demo-ir-team")
    if team is None:
        team = Team(team_id="demo-ir-team", name="Demo SOC")
        session.add(team)
        session.flush()
    users = {}
    for key in PEOPLE:
        name = f"demo-ir-{key}"
        user = session.get(User, name)
        if user is None:
            session.add(Principal(principal_id=name, kind="person", label=name))
            session.flush()
            # Fictional actors have NO passwords or tokens. Inspect as the local
            # console's own account, not as any of these seeded people.
            user = User(
                user_id=name,
                principal_id=name,
                username=name,
                full_name=name,
                email=f"{name}@example.invalid",
                role_id="role-analyst",
                is_verified=True,
            )
            session.add(user)
            session.add(TeamMembership(team_id=team.team_id, principal_id=name))
            session.flush()
        users[key] = user
    return team, users


def replay(session, case_id, *, degraded, close=True):
    """Play operator inputs with a historical demo clock. Never perform an act."""
    team, users = actors(session)
    lead, backup, service, soc, receiver = (users[k].username for k in PEOPLE)
    case = Case(
        case_id=case_id,
        team_id=team.team_id,
        status="open",
        priority="high",
        assignee=lead,
        title=f"[DEMO] Test workstation — {'degraded' if degraded else 'verified recovery'}",
        description="Fictional incident. All observations and connector receipts are synthetic.",
    )
    case.findings = [
        Finding(
            finding_id=f"{case_id}-finding",
            data_source="incident-demo",
            severity="high",
            title="Synthetic test workstation anomaly",
            description="Fictional beacon pattern on LAB-WS-07.",
            timestamp=utcnow() - timedelta(hours=2),
        )
    ]
    session.add(case)
    session.flush()
    CaseSLAService().assign_sla_to_case(case_id, session=session)
    now = utcnow() - timedelta(hours=2)

    def at(minutes):
        return (now + timedelta(minutes=minutes)).isoformat() + "Z"

    def command(actor, minute, command, **fields):
        user = users[actor]
        note_http_actor(
            username=user.username,
            principal_id=user.principal_id,
            via="cookie",
            person=True,
        )
        try:
            with patch.object(
                ir, "utcnow", return_value=now + timedelta(minutes=minute)
            ):
                return ir.apply(
                    session,
                    case_id,
                    user,
                    COMMAND.validate_python({"command": command, **fields}),
                )
        finally:
            clear_http_actor()

    def evidence(name, text, actor="soc", minute=0, kind="note"):
        row = CaseEvidenceService().add_evidence(
            case_id=case_id,
            evidence_type=kind,
            name=name,
            collected_by=users[actor].username,
            description=text,
            source="Synthetic lab fixture",
            session=session,
        )
        row.collected_at = now + timedelta(minutes=minute)
        session.flush()
        return row.evidence_id

    finding = evidence(
        "Synthetic alert extract",
        "Finding: simulated unusual outbound attempt on LAB-WS-07. No other service confirmed affected.",
    )
    command(
        "soc",
        0,
        "declare",
        lead=lead,
        backup=backup,
        due=at(5),
        assets="LAB-WS-07 / Lab inventory client",
        impact="One test operator cannot sync inventory. No production impact.",
        questions="Shared lab image scope is not verified.",
        evidence=[finding],
    )
    page = evidence(
        "Mock paging receipt",
        "Initial page accepted by the mock paging relay; person not yet acknowledged.",
        minute=1,
    )
    command("soc", 1, "page", delivery="sent", evidence=[page])
    if not degraded:
        command("lead", 3, "accept")
    owner = backup if degraded else lead
    aid = f"{case_id}-isolate"
    # A fixture for the existing approval/act row. Deliberately no tool, args,
    # installed binding, or real vendor ID a daemon could send anywhere.
    action = ApprovalAction(
        action_id=aid,
        action_type="isolate_host",
        target="LAB-WS-07",
        title="Isolate test workstation",
        description="SIMULATION ONLY",
        reason="Synthetic confirmed incident",
        evidence=[case.findings[0].finding_id],
        created_by=soc,
        created_by_principal_id=users["soc"].principal_id,
        status="pending",
        created_at=now + timedelta(minutes=2 if degraded else 8),
        parameters={"case_id": case_id, "until": at(24 * 60)},
    )
    session.add(action)
    session.flush()
    command(
        "soc",
        2 if degraded else 9,
        "containment",
        action_id=aid,
        owner=owner,
        approver=soc if degraded else lead,
        due=at(160),
        effect="Prevent test workstation network egress except management.",
        next_step="Obtain fresh isolating-state readback for mock-lab-ws-07; a queued receipt is insufficient.",
    )
    action.status = "approved"
    approver = users["soc" if degraded else "lead"]
    action.approved_by = approver.username
    action.approved_by_principal_id = approver.principal_id
    action.approved_at = now + timedelta(minutes=3 if degraded else 10)
    case_trail.append_approval(
        session,
        action=case_trail.APPROVE,
        principal_id=action.approved_by_principal_id,
        action_id=aid,
        username=approver.username,
        case_id=case_id,
    )
    action.status = "executed"
    action.executed_at = now + timedelta(minutes=4 if degraded else 11)
    action.execution_result = {
        "state": "requested",
        "vendor": "fictional-lab-mock",
        "vendor_id": "mock-lab-ws-07",
        "answer": {"mock": True, "receipt": "LAB-ISOLATION-01", "status": "queued"},
    }
    session.flush()
    with patch.object(
        ir, "utcnow", return_value=now + timedelta(minutes=6 if degraded else 11)
    ):
        requested = ir.view(session, case)
    if degraded:
        escalation = evidence(
            "Mock backup delivery",
            "Mock pager delivered to the backup at minute 7.",
            minute=7,
        )
        command(
            "soc",
            7,
            "escalate",
            due=at(15),
            delivery="delivered",
            evidence=[escalation],
        )
        command("backup", 8, "accept")
    else:
        action.execution_result = {
            **action.execution_result,
            "state": "contained",
            "read_at": at(12),
            "read": {"mock": True, "receipt": "LAB-ISOLATION-01", "status": "isolated"},
        }
        session.flush()
    task_view = command(
        "soc",
        16,
        "task",
        kind="remediation",
        owner=service,
        due=at(30),
        title="Reimage from clean lab image and remove stale startup item",
    )
    task = task_view["tasks_view"][0]["id"]
    fix = evidence(
        "Synthetic remediation record",
        "Lab image checksum verified and stale startup item absent after reimage.",
        "service",
        19,
    )
    command("service", 20, "complete", task_id=task, evidence=[fix])
    command(
        "soc",
        21,
        "criteria",
        service_owner=service,
        soc_reviewer=soc,
        service_check="Inventory client signs in and completes a sandbox sync.",
        sources=[SOURCE],
        activity="synthetic beacon pattern",
        start=at(25),
        end=at(40),
    )
    works = evidence(
        "Synthetic service smoke test",
        "Sandbox login and inventory sync succeeded.",
        "service",
        30,
    )
    command(
        "service",
        31,
        "check",
        role="service",
        result="pass",
        evidence=[works],
        observation="Sandbox sync succeeded.",
    )
    if degraded:
        soc_evidence = evidence(
            "Synthetic telemetry gap",
            "No heartbeat from minute 27 to 40. Recurrence cannot be assessed.",
            minute=41,
        )
        command(
            "soc",
            42,
            "check",
            role="soc",
            result="blocked",
            evidence=[soc_evidence],
            reporting=[],
            observation=f"{SOURCE} unavailable; no-recurrence check cannot be completed.",
            next_due=at(170),
            next_step="Restore heartbeat and attach proof of continuous coverage and no recurrence in a newly defined window.",
        )
    else:
        soc_evidence = evidence(
            "Synthetic coverage and recurrence review",
            "Heartbeat throughout minute 25–40; zero reviewed beacon matches.",
            minute=41,
        )
        command(
            "soc",
            42,
            "check",
            role="soc",
            result="pass",
            evidence=[soc_evidence],
            reporting=[SOURCE],
            no_recurrence=True,
            observation="Full window reporting; no repeat of reviewed activity.",
        )
    command(
        "soc",
        43,
        "task",
        kind="follow_up",
        owner=receiver,
        due=at(24 * 60),
        title="Review other workstations built from the shared lab image",
    )
    command(
        "soc",
        44,
        "handoff",
        receiver=receiver,
        impact=(
            "Synthetic service works; endpoint recovery not established."
            if degraded
            else "Lab inventory sync restored; no production impact."
        ),
        questions="Other shared-image workstation scope not yet verified.",
        evidence=[works, soc_evidence],
        next_step=(
            "Check the pending isolate state and heartbeat gap."
            if degraded
            else "Review shared lab image inventory."
        ),
        due=at(170),
    )
    current = command("next", 45, "accept_handoff")
    if not degraded and close:
        current = command(
            "lead",
            46,
            "close",
            reviewed=current["review_token"],
            final_impact="One test workstation briefly unavailable; no production impact.",
            evidence=[finding, works, soc_evidence],
            decision="Accept independent recovery checks; timed lab isolation will be queued for undo on close.",
        )
    return case, current, requested, command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    args = parser.parse_args()
    engine = demo_engine(args.database_url)
    # Never let the normal post-commit floor check open the app's ambient DB.
    with (
        Session(engine) as session,
        session.begin(),
        builtin_reader(),
        patch("core.response.ceiling.drop_after_commit"),
    ):
        for cid, degraded in ((HAPPY, False), (DEGRADED, True)):
            if session.get(Case, cid):
                parser.error(
                    f"{cid} already exists; use a fresh disposable demo database"
                )
            _, view, _, _ = replay(session, cid, degraded=degraded)
            label = (
                "closed, recovery verified"
                if view["closed"]
                else "open, recovery not verified"
            )
            print(f"{cid}: {label}")
            for blocker in view["blockers"]:
                print(
                    f"  {blocker['reason']} — {blocker['owner']} ({blocker['due'] or 'no deadline'}) · {blocker['next_step'] or ''}"
                )


if __name__ == "__main__":
    main()
