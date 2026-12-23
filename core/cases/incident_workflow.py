"""Operator attestations on the case. Reads derive state; nothing calls a connector."""

import json
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256

from sqlalchemy import select

from core.cases import case_records_service as records, case_trail
from core.cases.assignee import (
    CURRENT,
    owner_reads_case,
    owner_states,
    require_owner_reads,
    resolve_assignee,
)
from core.cases.case_handoff import require_owner_can_write
from core.cases.case_sla_service import CaseSLAService
from core.cases.closure import ClosureCategory
from core.cases.incident_commands import (
    Accept,
    Check,
    Close,
    Complete,
    ContainmentReview,
    Criteria,
    Declare,
    Escalate,
    Handoff,
    ManualVerification,
    Page,
    Task,
)
from core.exceptions import NotFoundError, SOCError
from core.response.approval_service import incident_containments
from core.response.proposal_targets import DONE_STATE, UNDONE_STATE
from core.storage.models import (
    Case,
    CaseAuditLog,
    CaseEscalation,
    CaseEvidence,
    Principal,
    User,
)
from core.time import utcnow


class IncidentRefused(SOCError):
    status_code = 409

    def __init__(self, reason):
        super().__init__(reason, "INCIDENT_WORKFLOW_REFUSED")


def _require(ok, reason):
    if not ok:
        raise IncidentRefused(reason)


def _utc(dt):
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def _stamp(dt):
    return _utc(dt).isoformat() + "Z"


def _time(value):
    return _utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def locked_case(session, case_id):
    return session.scalar(
        select(Case)
        .where(Case.case_id == case_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _person(session, case, name):
    name = resolve_assignee(session, name)
    require_owner_can_write(session, name)
    require_owner_reads(session, case, name)
    user = session.scalar(select(User).where(User.username == name))
    return {"name": name, "principal": user.principal_id}


def _same(person, user):
    return person["principal"] == user.principal_id and person["name"] == user.username


def _evidence(session, case):
    return {
        e.evidence_id: e
        for e in session.scalars(
            select(CaseEvidence).where(CaseEvidence.case_id == case.case_id)
        )
    }


def _proof(evidence, ids):
    _require(
        all(i in evidence for i in ids), "Use evidence already recorded on this case."
    )
    return list(dict.fromkeys(ids))


def _act_view(action, last_case, review, manual, evidence, human, now):
    params, result = action.parameters or {}, action.execution_result or {}
    state = result.get("state")
    receipt = result.get("read") or result.get("answer")
    is_undo = bool(params.get("undoes"))
    if state == UNDONE_STATE.get(action.action_type) and state is not None:
        status = "released"
    elif state == "failed" or action.status == "failed":
        status = "failed"
    elif action.status == "rejected":
        status = "rejected"
    elif action.status == "pending":
        status = "proposed"
    elif action.status == "approved":
        status = "approved"
    elif (
        action.status == "executed"
        and state == DONE_STATE.get(action.action_type)
        and receipt
        and not is_undo
    ):
        status = "confirmed"
    elif state == "requested":
        status = "requested"
    else:
        status = "unknown"
    connector_status = status
    verified_manually = bool(
        manual
        and manual["evidence_id"] in evidence
        and human
        and not is_undo
        and status in ("requested", "unknown")
        and action.status == "executed"
        and manual["connector_state"] == state
    )
    if verified_manually:
        status = "confirmed"
    until = params.get("until")
    if status in ("released", "rejected"):
        disposition = "no_active_containment"
    elif params.get("ended") or (until and _time(until) <= now):
        disposition = "already_due"
    elif not until:
        disposition = "no_automatic_undo"
    elif action.status == "executed" and last_case:
        disposition = "undo_on_close"
    else:
        disposition = "expires_at_deadline"
    return {
        "id": action.action_id,
        "kind": action.action_type,
        "title": action.title,
        "target": action.target,
        "vendor_target": result.get("vendor_id"),
        "status": status,
        "connector_status": connector_status,
        "connector_state": state,
        "executed": action.status == "executed",
        "approver": action.approved_by,
        "human_approved": human,
        "receipt": receipt,
        "vendor": result.get("vendor"),
        "previously_confirmed": bool(
            not is_undo and status == "released" and result.get("undone_by") and receipt
        ),
        "receipt_at": result.get("read_at")
        or (_stamp(action.executed_at) if action.executed_at else None),
        "error": result.get("error"),
        "review": review,
        "until": until,
        "disposition": disposition,
        "undoes": params.get("undoes"),
        "manual": manual if verified_manually else None,
    }


def _acts(session, case, data, evidence, now, lock):
    rows = incident_containments(session, case.case_id, lock=lock)
    _require(
        rows is not None,
        "A containment decision is in progress. Refresh and review again.",
    )
    people = (
        {
            pid
            for pid in session.scalars(
                select(Principal.principal_id).where(
                    Principal.kind == "person",
                    Principal.principal_id.in_(
                        {
                            a.approved_by_principal_id
                            for a, _ in rows
                            if a and a.approved_by_principal_id
                        }
                    ),
                )
            )
        }
        if rows
        else set()
    )
    return [
        (
            _act_view(
                a,
                last,
                data["reviews"].get(a.action_id),
                data["manual"].get(a.action_id),
                evidence,
                a.approved_by_principal_id in people,
                now,
            )
            if a
            else {"status": "restricted"}
        )
        for a, last in rows
    ]


def _snapshot(acts):
    return [{k: v for k, v in a.items() if k not in ("receipt", "error")} for a in acts]


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _task_view(task, link, evidence):
    proof = link.get("completion")
    complete = task.status == "completed" and bool(
        proof
        and task.completed_at
        and _stamp(task.completed_at) == proof["at"]
        and all(i in evidence for i in proof["evidence"])
    )
    return {
        "id": task.task_id,
        "title": task.title,
        "owner": task.assignee,
        "due": _stamp(task.due_date) if task.due_date else None,
        "kind": link["kind"],
        "status": task.status,
        "verified_completion": complete,
        "completion": proof if complete else None,
    }


def view(session, case, *, lock=False):
    data = case.incident_workflow
    if data is None:
        return None
    now = utcnow()
    evidence = _evidence(session, case)
    acts = _acts(session, case, data, evidence, now, lock)
    tasks = [
        _task_view(t, data["tasks"][str(t.task_id)], evidence)
        for t in sorted(
            records.tasks_on_case(session, case.case_id), key=lambda t: t.task_id
        )
        if str(t.task_id) in data["tasks"]
    ]
    remed = [t for t in tasks if t["kind"] == "remediation"]
    handoff, criteria = data.get("handoff"), data.get("criteria")
    accept = data.get("ownership")
    overdue = not accept and now >= _time(data["ack_due"])
    pending = []

    def need(text, owner=None, due=None, next_step=None):
        pending.append(
            {
                "reason": text,
                "owner": owner or data["current_lead"]["name"],
                "due": due,
                "next_step": next_step,
            }
        )

    if not accept:
        if overdue and not data.get("escalation"):
            need(
                "Ownership acknowledgment overdue",
                data["backup"]["name"],
                data["ack_due"],
                "Record backup escalation delivery and obtain their acknowledgment.",
            )
        else:
            need(
                (
                    "Ownership acknowledgment overdue"
                    if overdue
                    else "Ownership not accepted"
                ),
                due=data["ack_due"],
                next_step="Named lead must acknowledge on the case.",
            )
    if not any(
        a.get("human_approved")
        and (a["status"] == "confirmed" or a.get("previously_confirmed"))
        for a in acts
    ):
        need(
            "No containment confirmed",
            next_step="Obtain a vendor state read or documented independent verification.",
        )
    for act in acts:
        if act["status"] == "restricted":
            need("A linked containment cannot be reviewed with your access.")
            continue
        review = act["review"] or {}
        if act["status"] not in ("confirmed", "released", "rejected"):
            need(
                f"{act['target']}: containment {act['status']}",
                review.get("owner"),
                review.get("due"),
                review.get("next_step")
                or "Record an owned containment review and obtain a state read.",
            )
        elif (act["status"] == "confirmed" or act["previously_confirmed"]) and (
            not act["review"] or not act["human_approved"]
        ):
            need(f"{act['target']}: human approval and owned review required")
        elif act["status"] == "confirmed" and act["disposition"] == "already_due":
            need(
                f"{act['target']}: containment is due to end; confirm its disposition",
                review.get("owner"),
                review.get("due"),
            )
    if not remed or len(tasks) != len(data["tasks"]):
        need("Record remediation tasks; a linked task may be missing.")
    for task in remed:
        if not (task["verified_completion"] and task["owner"] and task["due"]):
            need(
                f"Remediation not verified: {task['title']}",
                task["owner"],
                task["due"],
                "Complete the task with correction evidence, not the containment receipt.",
            )
    recovered = bool(criteria)
    for role in ("service", "soc"):
        check = data["checks"].get(role)
        if (
            not criteria
            or not check
            or check["result"] != "pass"
            or not all(i in evidence for i in check["evidence"])
        ):
            recovered = False
            reason = (
                check["observation"]
                if check and check["result"] != "pass"
                else f"{role.upper()} check or its evidence is missing"
            )
            need(
                f"Recovery not verified: {reason}",
                criteria[f"{role}_person"]["name"] if criteria else None,
                (
                    check.get("next_due")
                    if check
                    else (criteria["end"] if criteria else None)
                ),
                (check.get("next_step") if check else None)
                or "Record the required check with case evidence.",
            )
    snapshot = _snapshot(acts)
    if (
        not handoff
        or not handoff.get("accepted")
        or not handoff.get("after_recovery")
        or (
            not all(i in evidence for i in handoff["evidence"])
            or (
                case.status != "closed"
                and handoff["containment_revision"] != _digest(snapshot)
            )
        )
    ):
        need(
            "A current, post-recovery handoff must be accepted",
            handoff["receiver"]["name"] if handoff else None,
            handoff["due"] if handoff else None,
            handoff["next_step"] if handoff else "Send a shift brief.",
        )
    follow_ups = [
        t
        for t in tasks
        if t["kind"] == "follow_up"
        and t["owner"]
        and t["due"]
        and t["status"] not in ("completed", "cancelled")
    ]
    owners = owner_states(session, (t["owner"] for t in follow_ups))
    if not follow_ups:
        need("Record an open follow-up with an owner and due time.")
    for task in follow_ups:
        if owners.get(task["owner"]) != CURRENT or not owner_reads_case(
            session, case, task["owner"]
        ):
            need(
                f"Follow-up needs a current owner who can read this case: {task['title']}",
                due=task["due"],
            )
    if not all(i in evidence for i in data["declaration"]["evidence"]):
        need("Incident declaration evidence is missing.")
    if case.status == "closed":
        pending = []
    preview = _digest([case.case_id, data, acts, tasks, case.team_id, case.priority])
    visible = {a["id"] for a in acts if "id" in a}
    public = {
        k: v for k, v in data.items() if k not in ("reviews", "manual", "close_review")
    }
    if handoff:
        public["handoff"] = {
            **handoff,
            "containment": [
                a if a["id"] in visible else {"status": "restricted"}
                for a in handoff.get("containment", [])
            ],
        }
    if decision := data.get("close_review"):
        public["close_review"] = {
            **decision,
            "containment": [
                a if a["id"] in visible else {"status": "restricted"}
                for a in decision["containment"]
            ],
        }
    return {
        **public,
        "team": case.team.name if case.team else case.team_id,
        "severity": case.priority,
        "case_assignee": case.assignee,
        "sla": CaseSLAService().get_sla_status(case.case_id, session),
        "closed": case.status == "closed",
        "ownership_overdue": overdue,
        "containments": acts,
        "tasks_view": tasks,
        "recovery_verified": recovered,
        "blockers": pending,
        "review_token": preview,
        "evidence_view": {
            i: {
                "name": e.name,
                "type": e.evidence_type,
                "source": e.source,
                "description": e.description,
                "by": e.collected_by,
                "at": _stamp(e.collected_at),
            }
            for i, e in evidence.items()
        },
    }


def _audit(session, case, username, command, details):
    text = json.dumps(details, sort_keys=True)
    case_trail.append_or_legacy(
        session,
        action="case.incident",
        case_id=case.case_id,
        signed_in=username,
        operator_text=text,
        ids=lambda: {"operation": command},
        legacy=CaseAuditLog(
            entity_type="case",
            entity_id=case.case_id,
            action="incident",
            field_name=command,
            new_value=text,
            changed_by=username,
        ),
    )


def guard_close(session, case, category, username, review, *, by_model):
    if case.incident_workflow is None:
        return
    from core.cases.agent_closure import closing_person
    from core.auth.current_user import DEV_MODE

    _require(
        review is not None
        and category == ClosureCategory.RESOLVED
        and not by_model
        and (DEV_MODE or closing_person() == username),
        "Use the Incident Workflow close review on the case. Other close paths cannot close a declared incident.",
    )
    current = view(session, case, lock=True)
    _require(not current["closed"], "Incident is already closed.")
    _require(
        not current["blockers"], "; ".join(b["reason"] for b in current["blockers"])
    )
    _require(
        review.reviewed == current["review_token"],
        "Case facts or containment changed. Refresh and review before closing.",
    )
    decision = {
        "by": username,
        "at": _stamp(utcnow()),
        "decision": review.decision,
        "final_impact": review.final_impact,
        "evidence": _proof(current["evidence_view"], review.evidence),
        "containment": _snapshot(current["containments"]),
        "follow_ups": [t for t in current["tasks_view"] if t["kind"] == "follow_up"],
    }
    case.incident_workflow = {**case.incident_workflow, "close_review": decision}
    _audit(session, case, username, "close", decision)


def apply(session, case_id, user, cmd):
    """The HTTP boundary checks direct person authentication and permissions."""
    case = locked_case(session, case_id)
    if case is None:
        raise NotFoundError("Case not found")
    records.readable_case(session, case_id)
    _require(
        case.status != "closed", "Reopen the case before recording incident facts."
    )
    now = utcnow()
    stamp = {"by": user.username, "at": _stamp(now)}
    evidence = _evidence(session, case)
    raw = cmd.model_dump(mode="json", exclude={"command", "reviewed"})
    data = deepcopy(case.incident_workflow)
    if isinstance(cmd, Declare):
        _require(data is None, "Incident already declared.")
        lead, backup = (_person(session, case, name) for name in (cmd.lead, cmd.backup))
        _require(lead != backup, "Choose a different backup.")
        data = {
            "declaration": {
                **stamp,
                "assets": cmd.assets,
                "impact": cmd.impact,
                "questions": cmd.questions,
                "evidence": _proof(evidence, cmd.evidence),
            },
            "lead": lead,
            "current_lead": lead,
            "backup": backup,
            "ack_due": _stamp(cmd.due),
            "initial_ack_due": _stamp(cmd.due),
            "reviews": {},
            "manual": {},
            "tasks": {},
            "checks": {},
        }
    else:
        _require(data is not None, "Declare the incident first.")
        if isinstance(cmd, Page):
            data["page"] = {**stamp, **raw, "evidence": _proof(evidence, cmd.evidence)}
        elif isinstance(cmd, Escalate):
            _require(
                not data.get("ownership")
                and (data.get("escalation") or now >= _time(data["ack_due"])),
                "Ownership must be unacknowledged and overdue before escalation.",
            )
            backup = _person(session, case, data["backup"]["name"])
            _require(backup == data["backup"], "Backup account has changed.")
            proof = _proof(evidence, cmd.evidence)
            previous = data.get("escalation")
            row = session.get(CaseEscalation, previous["id"]) if previous else None
            if row is None:
                row = CaseEscalation(
                    case_id=case_id,
                    escalated_from=data["lead"]["name"],
                    escalated_to=backup["name"],
                    reason="Ownership acknowledgment overdue",
                    urgency_level=case.priority,
                    status="pending",
                )
                session.add(row)
                session.flush()
            data.update(
                current_lead=backup,
                ack_due=_stamp(cmd.due),
                escalation={
                    **stamp,
                    "id": row.escalation_id,
                    "reason": row.reason,
                    "delivery": cmd.delivery,
                    "evidence": proof,
                },
            )
        elif isinstance(cmd, Accept):
            if cmd.command == "accept":
                _require(
                    _same(data["current_lead"], user) and not data.get("ownership"),
                    "Only the named incident lead can accept outstanding ownership.",
                )
                data["ownership"] = stamp
                if data.get("escalation") and (
                    row := session.get(CaseEscalation, data["escalation"]["id"])
                ):
                    row.status, row.acknowledged_at = "acknowledged", now
            else:
                h = data.get("handoff")
                _require(
                    h and not h.get("accepted") and _same(h["receiver"], user),
                    "Only the named receiving owner can accept this handoff.",
                )
                _require(
                    h["containment_revision"]
                    == _digest(
                        _snapshot(_acts(session, case, data, evidence, now, False))
                    ),
                    "Containment changed. Send a fresh brief first.",
                )
                _proof(evidence, h["evidence"])
                h["accepted"] = stamp
        elif isinstance(cmd, (ContainmentReview, ManualVerification)):
            act = next(
                (
                    a
                    for a in _acts(session, case, data, evidence, now, False)
                    if a.get("id") == cmd.action_id
                ),
                None,
            )
            _require(
                act, "Use an existing, readable containment approval on this case."
            )
            if isinstance(cmd, ContainmentReview):
                owner = _person(session, case, cmd.owner)
                data["reviews"][cmd.action_id] = {
                    **stamp,
                    **raw,
                    "owner": owner["name"],
                    "approver": _person(session, case, cmd.approver)["name"],
                    "due": _stamp(cmd.due),
                }
            else:
                _require(
                    act["executed"]
                    and act["human_approved"]
                    and act["connector_status"] in ("requested", "unknown")
                    and not act["undoes"],
                    "Manual verification requires a human-approved act with unconfirmed execution.",
                )
                _proof(evidence, [cmd.evidence_id])
                proof = evidence[cmd.evidence_id]
                _require(
                    proof.evidence_type == "incident_manual_containment"
                    and proof.description
                    and proof.source,
                    "Attach independent manual containment evidence with source and observed effect (not a request receipt).",
                )
                data["manual"][cmd.action_id] = {
                    **stamp,
                    **raw,
                    "connector_state": act["connector_state"],
                }
            data.pop("handoff", None)
        elif isinstance(cmd, Task):
            owner = _person(session, case, cmd.owner)
            task = records.add_task(
                session,
                case_id,
                title=cmd.title,
                description=None,
                assignee=owner["name"],
                priority=case.priority,
                due_date=_utc(cmd.due),
                checklist_items=None,
                signed_in=user.username,
            )
            data["tasks"][str(task.task_id)] = {"kind": cmd.kind, "owner": owner}
            raw["task_id"] = task.task_id
            if cmd.kind == "remediation":
                data.pop("criteria", None)
                data["checks"] = {}
                data.pop("handoff", None)
        elif isinstance(cmd, Complete):
            task = next(
                (
                    t
                    for t in records.tasks_on_case(session, case_id)
                    if t.task_id == cmd.task_id
                ),
                None,
            )
            link = data["tasks"].get(str(cmd.task_id))
            _require(
                task and link and task.assignee == user.username and task.due_date,
                "Only the assigned owner of a tracked, due-dated task can attest completion.",
            )
            proof = _proof(evidence, cmd.evidence)
            _require(
                not any(
                    evidence[i].evidence_type
                    in ("incident_manual_containment", "containment_receipt")
                    for i in proof
                ),
                "Use correction evidence, not containment verification or a receipt.",
            )
            records.update_task(
                session,
                task.task_id,
                {"status": "completed", "completed_at": now},
                signed_in=user.username,
                case_id=case_id,
            )
            link["completion"] = {**stamp, "evidence": proof}
            if link["kind"] == "remediation":
                data.pop("criteria", None)
                data["checks"] = {}
                data.pop("handoff", None)
        elif isinstance(cmd, Criteria):
            remediation = [
                t
                for t in view(session, case)["tasks_view"]
                if t["kind"] == "remediation"
            ]
            _require(
                remediation and all(t["verified_completion"] for t in remediation),
                "Record and verify remediation before planning recovery checks.",
            )
            service, soc = (
                _person(session, case, name)
                for name in (cmd.service_owner, cmd.soc_reviewer)
            )
            _require(service != soc, "Name independent service and SOC reviewers.")
            _require(
                _utc(cmd.end) > _utc(cmd.start) >= now,
                "Define a future observation window before verification.",
            )
            data["criteria"] = {
                **stamp,
                "service_person": service,
                "soc_person": soc,
                "service_check": cmd.service_check,
                "sources": list(dict.fromkeys(cmd.sources)),
                "activity": cmd.activity,
                "start": _stamp(cmd.start),
                "end": _stamp(cmd.end),
            }
            data["checks"] = {}
            data.pop("handoff", None)
        elif isinstance(cmd, Check):
            criteria = data.get("criteria")
            _require(
                criteria and _same(criteria[f"{cmd.role}_person"], user),
                "Only the named reviewer can submit this check.",
            )
            _require(
                cmd.result == "pass" or (cmd.next_due and cmd.next_step),
                "A failed or blocked check needs an owned next step and due time.",
            )
            proof = _proof(evidence, cmd.evidence)
            if cmd.result == "pass":
                _require(
                    now >= _time(criteria["start"]),
                    "The planned recovery window has not started.",
                )
                _require(
                    all(
                        evidence[i].collected_at >= _time(criteria["start"])
                        for i in proof
                    ),
                    "Use evidence collected in or after the planned recovery window.",
                )
                if cmd.role == "soc":
                    missing = set(criteria["sources"]) - set(cmd.reporting)
                    _require(
                        not missing,
                        "Required telemetry not reporting: "
                        + ", ".join(sorted(missing)),
                    )
                    previous = data["checks"].get("soc")
                    _require(
                        not previous or previous["result"] == "pass",
                        "The prior observation window did not pass. Plan a new window before recording SOC pass.",
                    )
                    _require(
                        now >= _time(criteria["end"]) and cmd.no_recurrence,
                        "SOC pass needs the completed window and an explicit no-recurrence check.",
                    )
            data["checks"][cmd.role] = {
                **stamp,
                **raw,
                "evidence": proof,
                "next_due": _stamp(cmd.next_due) if cmd.next_due else None,
            }
            data.pop("handoff", None)
        elif isinstance(cmd, Handoff):
            current = view(session, case)
            receiver = _person(session, case, cmd.receiver)
            _require(
                not _same(receiver, user),
                "Choose a receiving owner other than yourself.",
            )
            _require(
                all(a["status"] != "restricted" for a in current["containments"]),
                "A restricted containment prevents preparing this brief.",
            )
            # Never persist vendor receipts or other cases' metadata in the brief.
            raw["containment"] = [
                {k: a[k] for k in ("id", "status", "disposition")}
                for a in current["containments"]
            ]
            data["handoff"] = {
                **stamp,
                **raw,
                "receiver": receiver,
                "due": _stamp(cmd.due),
                "evidence": _proof(evidence, cmd.evidence),
                "after_recovery": current["recovery_verified"],
                "containment_revision": _digest(_snapshot(current["containments"])),
            }
        elif isinstance(cmd, Close):
            from core.cases.case_workflow_service import CaseWorkflowService

            CaseWorkflowService().close_case(
                session,
                case_id,
                closure_category=ClosureCategory.RESOLVED,
                closed_by=user.username,
                closure_notes=f"{cmd.decision}\n\nFinal impact: {cmd.final_impact}",
                take_ownership=False,
                incident_review=cmd,
            )
            return view(session, case)
    case.incident_workflow = data
    _audit(session, case, user.username, cmd.command, raw)
    return view(session, case)
