# Incident Workflow: test-workstation demo

This is a reference workflow for one fictional incident on `LAB-WS-07`. The two cases are alternative outcomes, not two incidents. All findings, pages, endpoint receipts, and check results are synthetic. The seed writes to a **disposable local PostgreSQL database only**; it does not use an endpoint connector, a pager, credentials for the demo actors, or an LLM. Do not seed into a production installation or point a connector-enabled stack at the demo database. Leave the daemon off for this walkthrough: the timed action deliberately exercises the close-to-undo queue, not vendor undo.

## Run it

From the repo root with Vigil's Python dependencies installed, start a disposable local PostgreSQL instance. For example:

```sh
docker run --rm -d --name vigil-incident-demo \
  -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=vigil_incident_demo \
  -p 127.0.0.1:55437:5432 postgres:19-alpine
# Wait for `docker exec vigil-incident-demo pg_isready -U postgres` to succeed.
export VIGIL_DISABLE_DOTENV=1
export JWT_SECRET_KEY=disposable-incident-demo-only
DEMO_DB=postgresql://postgres@127.0.0.1:55437/vigil_incident_demo
python -m core.upgrade --database-url "$DEMO_DB" --restore-point disposable-demo
python -m scripts.seed_incident_workflow --database-url "$DEMO_DB"
```

The seed prints the two outcomes and the degraded case's owned blockers. To see the case view, point a **separate local Vigil API and web console** at this same demo database, using a clean state directory, no configured integrations, no agent services, and no daemon. Sign in with your normal local console operator (the fictional operators have no sign-in credentials). Open **Summary** on:

- `/cases?case=demo-ir-workstation-happy`
- `/cases?case=demo-ir-workstation-degraded`

The happy case is in the closed list. The seed replays the lifecycle once and refuses to overwrite either case. Stop the disposable database when finished (`docker stop vigil-incident-demo`).

## Take the next shift

1. **Happy path.** Read the assignment, sent page, and the incident lead's own acceptance as three distinct facts. Open the stored connector receipt: this is an isolation *state read*, not just the queued request. Compare it with the reimage task's correction evidence. The service owner checked sandbox inventory sync; a different SOC reviewer checked continuous heartbeat and no recurrence over the planned window. Find the receiving owner's acknowledgment, final impact, and the owner and deadline for the shared-image follow-up. In the closure decision, read **Closing queues undo**. In the current containment row, confirm it is due to end, **not reported released**.
2. **Degraded path.** The first deadline was missed; mock escalation was delivered to the backup, who separately accepted ownership. Open the request receipt: it says queued. The backup owns obtaining fresh isolation-state evidence. The service smoke test passed, but required endpoint heartbeat was unavailable. The SOC reviewer owns restoring visibility, planning a new window, and attaching coverage and no-recurrence evidence. The accepted interim brief does not substitute for a post-recovery brief. **Recovery not verified** and the case stays open.
3. **Operate on an existing case.** Add the evidence to the case, then declare from Summary. Team and severity come from the case's team and priority. The ownership deadline is separate from the normal case SLA. Record page/escalation delivery using a receipt or an operator observation; recording it does not send anything. Use the existing approval queue and the Incident Workflow review fields for the expected effect, owner, deadline, and next check. Manual verification needs an independent observation of the exact target in case evidence, not a page or request receipt. Use the tracked task and check actions to attach evidence by its case ID. Send the brief to a different signed-in receiver. For closure, use **Review and close** on the Incident Workflow; refresh if the records changed. Untimed acts are not undone by closure; shared timed acts can remain until their deadline or until their last linked case closes; timed acts ended by closure still require daemon execution and vendor confirmation. Chat or a generated summary cannot make these decisions.

## Verification and limits

```sh
VIGIL_INCIDENT_TEST_DATABASE_URL="$DEMO_DB" \
  python -m pytest -o addopts='' -q tests/unit/test_incident_workflow.py
```

The PostgreSQL replay asserts both outcomes, persisted audit decisions, distinct reviewers, required telemetry, restricted visibility, rejection of a stale close review, and that close queues undo without claiming release. The seed exercises the actual case, approval, evidence, task, escalation, and close records; simulated receipt and delivery fixture data stand in for external systems. It is **not** a production-readiness claim. Validate against a non-production real connector before relying on it: exact target resolution, asynchronous request/readback and failure mapping, stale or lost telemetry and delayed/out-of-order receipt handling, real pager delivery and acknowledgment, and undo execution/readback (including retry and multi-case timing). No scheduler delivers escalation from this reference panel. A human records verifiable delivery and is responsible for follow-through.
