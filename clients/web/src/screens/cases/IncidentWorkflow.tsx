import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { casesApi, incidentApi } from '../../services/api'
import { UtcTime } from '../../shared/UtcTime'
import { errorDetail } from './caseFormat'

type Person = { name: string }
type Stamp = { by: string; at: string }
type Proof = Stamp & { evidence: number[] }
type Next = { reason: string; owner: string; due?: string; next_step?: string }
type Act = {
  id?: string; title: string; target: string; vendor_target?: string; status: string; connector_status: string
  approver?: string; human_approved: boolean; disposition: string; until?: string; undoes?: string
  receipt?: unknown; receipt_at?: string; vendor?: string; error?: string
  review?: { effect: string; approver: string; owner: string; due: string; next_step: string }
  manual?: Stamp & { evidence_id: number; observation: string }
}
type Task = { id: number; kind: string; title: string; status: string; owner: string; due?: string; completion?: Proof }
type Evidence = { name: string; type: string; source?: string | null; description?: string | null }
type Incident = {
  declaration: Proof & { assets: string; impact: string; questions: string }
  team: string; severity: string; case_assignee?: string; closed: boolean; ownership_overdue: boolean
  sla?: { response_due: string; resolution_due: string; response_completed: boolean; resolution_completed: boolean; health_status: string } | null
  lead: Person; current_lead: Person; backup: Person; ack_due: string; initial_ack_due: string; ownership?: Stamp
  page?: Proof & { delivery: string }; escalation?: Proof & { delivery: string; reason: string }
  containments: Act[]; tasks_view: Task[]; blockers: Next[]; evidence_view: Record<number, Evidence>
  criteria?: { service_person: Person; soc_person: Person; service_check: string; activity: string; sources: string[]; start: string; end: string }
  checks: Partial<Record<'service' | 'soc', Proof & { result: string; observation: string; reporting: string[] }>>
  recovery_verified: boolean; review_token: string
  handoff?: Proof & { receiver: Person; impact: string; questions: string; next_step: string; due: string; accepted?: Stamp; containment: Pick<Act, 'id' | 'status' | 'disposition'>[] }
  close_review?: Proof & { decision: string; final_impact: string; containment: Act[]; follow_ups: Task[] }
}

const disposition: Record<string, string> = {
  no_active_containment: 'No active containment recorded',
  no_automatic_undo: 'No automatic undo on close',
  already_due: 'Already due to end; release is not confirmed',
  undo_on_close: 'Closing queues undo (not proof of release)',
  expires_at_deadline: 'Close does not end this action now; scheduled to expire',
}
const time = (value?: string) => value ? <UtcTime at={value} utc /> : '—'
const stamp = (s: Stamp) => <>{s.by} · {time(s.at)}</>

type Field = [key: string, label: string, kind?: string, choices?: string[]]
const due = (key = 'due', label = 'Due time (UTC)'): Field => [key, label, 'time']
const proof: Field = ['evidence', 'Case evidence IDs (comma-separated)', 'ids']
const delivery: Field = ['delivery', 'Delivery observed', 'select', ['sent', 'delivered', 'failed', 'unknown']]
const commands: Record<string, { label: string; fields: Field[] }> = {
  declare: { label: 'Declare confirmed incident', fields: [['lead', 'Incident lead username'], ['backup', 'Escalation owner / backup username'], due('due', 'Acknowledge by (UTC)'), ['assets', 'Affected assets or services'], ['impact', 'Known impact'], ['questions', 'Open questions / unverified scope'], proof] },
  page: { label: 'Record initial page', fields: [delivery, proof] },
  accept: { label: 'Accept ownership', fields: [] },
  escalate: { label: 'Record backup escalation', fields: [delivery, proof, due('due', 'Backup acknowledgment due (UTC)')] },
  containment: { label: 'Review containment', fields: [['action_id', 'Containment approval', 'act'], ['effect', 'Expected effect'], ['approver', 'Proposed approver username'], ['owner', 'Review owner username'], due('due', 'Review deadline (UTC)'), ['next_step', 'Next verification step']] },
  manual_verification: { label: 'Attest manual containment verification', fields: [['action_id', 'Containment approval', 'act'], ['evidence_id', 'Independent manual evidence ID (not a request receipt)', 'number'], ['observation', 'Observed effect on this exact target']] },
  task: { label: 'Add owned task', fields: [['kind', 'Task type', 'select', ['remediation', 'follow_up']], ['title', 'Task'], ['owner', 'Owner username'], due()] },
  complete: { label: 'Attest task completion', fields: [['task_id', 'Task ID', 'number'], proof] },
  criteria: { label: 'Plan recovery checks', fields: [['service_owner', 'Service owner username'], ['soc_reviewer', 'Independent SOC reviewer username'], ['service_check', 'What must work?'], ['sources', 'Required telemetry (comma-separated)', 'list'], ['activity', 'Activity to review for recurrence'], due('start', 'Observation starts (UTC)'), due('end', 'Observation ends (UTC)')] },
  check: { label: 'Record a recovery check', fields: [['role', 'Reviewer role', 'select', ['service', 'soc']], ['result', 'Result', 'select', ['blocked', 'fail', 'pass']], proof, ['observation', 'Observation or blocker (include missing sources)'], ['reporting', 'Sources reporting for full window (SOC, comma-separated)', 'optionalList'], ['no_recurrence', 'SOC: reviewed activity did not recur in the full window', 'checkbox'], ['next_step', 'Next check / evidence needed (required if not pass)', 'optional'], ['next_due', 'Next check time UTC (required if not pass)', 'optionalTime']] },
  handoff: { label: 'Send shift brief', fields: [['receiver', 'Receiving owner username'], ['impact', 'Current impact'], ['questions', 'Open questions / unverified scope'], proof, ['next_step', 'Next action'], due()] },
  accept_handoff: { label: 'Accept shift handoff', fields: [] },
  close: { label: 'Review and close', fields: [['decision', 'Close decision and rationale'], ['final_impact', 'Final business impact'], proof, ['reviewed', 'I reviewed each containment disposition shown here', 'checkbox']] },
}

function DetailLink({ id, children, chip = false }: { id: string; children: ReactNode; chip?: boolean }) {
  return <a className={chip ? 'cite-chip evidence' : 'ir-detail-link'} href={`#${id}`} onClick={event => {
    const detail = document.getElementById(id)
    if (!(detail instanceof HTMLDetailsElement)) return
    event.preventDefault()
    for (let section: HTMLElement | null = detail; section; section = section.parentElement) {
      if (section instanceof HTMLDetailsElement) section.open = true
    }
    detail.scrollIntoView({ block: 'nearest' })
    detail.querySelector('summary')?.focus({ preventScroll: true })
  }}>{children}</a>
}

function EvidenceLinks({ ids }: { ids: number[] }) {
  return <>{ids.map(id => <DetailLink key={id} id={`incident-evidence-${id}`} chip>Evidence #{id}</DetailLink>)}</>
}

function ShiftSnapshot({ row, base }: { row: Incident; base: string }) {
  const confirmed = row.containments.filter(a => a.status === 'confirmed')
  const unresolved = row.containments.filter(a => !['confirmed', 'released', 'rejected'].includes(a.status))
  const pendingUndo = confirmed.filter(a => a.disposition === 'already_due')
  const soc = row.checks.soc
  const openTasks = row.tasks_view.filter(t => t.kind === 'follow_up' && !['completed', 'cancelled'].includes(t.status))
  const dueBlockers = row.blockers.filter(b => b.due)
  const next = row.closed ? openTasks.slice(0, 2).map(t => ({ reason: t.title, owner: t.owner, due: t.due })) : (dueBlockers.length ? dueBlockers : row.blockers).slice(0, 2)
  const containment = unresolved.length ? (
    confirmed.length === 0 && unresolved.every(a => a.status === 'requested') ? 'Requested, not confirmed' : `${confirmed.length} confirmed · ${unresolved.length} unresolved`
  ) : confirmed.length ? `${confirmed.length} confirmed` : 'None in force recorded'
  const impact = row.close_review ?? row.handoff ?? row.declaration
  return <>
    <div className="ir-impact">
      <div><span className="ir-kicker">{row.closed ? 'Closed incident · final impact' : 'Open incident · current impact'}</span><p>{row.close_review?.final_impact ?? row.handoff?.impact ?? row.declaration.impact} <EvidenceLinks ids={impact.evidence} /></p></div>
      <span className="ir-asset">{row.declaration.assets} · {row.team}</span>
    </div>
    <dl className="ir-status">
      <div><dt>Ownership</dt><dd className={row.ownership ? 'good' : 'ask'}>{row.ownership ? 'Accepted' : row.ownership_overdue ? 'Acknowledgment overdue' : 'Awaiting acknowledgment'}</dd><dd>{row.current_lead.name}{row.escalation && ` · backup page ${row.escalation.delivery}`}</dd><dd><DetailLink id={`${base}-ownership`}>Assignment and paging</DetailLink></dd></div>
      <div><dt>Containment</dt><dd className={unresolved.length || pendingUndo.length ? 'ask' : confirmed.length ? 'good' : ''}>{containment}</dd><dd>{pendingUndo.length ? 'Undo due · release not verified' : unresolved.length && unresolved.every(a => a.status === 'requested') ? 'Request receipt only' : 'State from recorded evidence'}</dd><dd><DetailLink id={`${base}-containment`}>Receipts and closure effects</DetailLink></dd></div>
      <div><dt>Recovery</dt><dd className={row.recovery_verified ? 'good' : 'ask'}>{row.recovery_verified ? 'Recovery verified' : 'Recovery not verified'}</dd><dd>{row.recovery_verified ? 'Service and SOC checks passed' : soc?.result === 'blocked' ? soc.observation : row.checks.service?.result === 'pass' ? 'Service check passed; SOC verification outstanding' : 'Required checks not complete'}</dd><dd><DetailLink id={`${base}-recovery`}>Checks and evidence</DetailLink></dd></div>
      <div><dt>Shift handoff</dt><dd className={row.handoff?.accepted ? 'good' : ''}>{row.handoff?.accepted ? 'Accepted' : row.handoff ? 'Awaiting acknowledgment' : 'Not recorded'}</dd><dd>{row.handoff?.receiver.name ?? 'No receiving owner'}</dd><dd><DetailLink id={`${base}-handoff`}>Shift brief and decision</DetailLink></dd></div>
    </dl>
    {(next.length > 0 || row.blockers.length > 0) && <div className="ir-next">
      <strong>{row.closed ? 'Owned follow-up' : 'Next actions · closure blocked'}</strong>
      {next.map((n, i) => <div key={i}>{n.reason} <span>— {n.owner}{n.due && <> · Due {time(n.due)}</>}</span></div>)}
      {!row.closed && <DetailLink id={`${base}-handoff`}>All closure blockers and evidence needed</DetailLink>}
    </div>}
  </>
}

function ActLine({ act }: { act: Act }) {
  if (!act.id) return <li>Restricted containment · review with an authorized reader.</li>
  return <li>
    <b>{act.target} · {act.status}</b> — {act.title} ({act.id}){act.undoes && ` · undo of ${act.undoes}`}
    <div>{act.approver ? `Approval: ${act.approver}${act.human_approved ? '' : ' (not a verified person)'}` : 'No approver recorded'}{act.vendor_target && ` · Vendor target: ${act.vendor_target}`}</div>
    <div>{act.status === 'confirmed' && act.disposition === 'no_automatic_undo' ? 'Remains in force on close; no automatic undo' : disposition[act.disposition]}{act.until && <> · Deadline {time(act.until)}</>}</div>
    {act.review && <div>Expected: {act.review.effect}. Proposed approver: {act.review.approver}. Next: {act.review.next_step} — {act.review.owner}, {time(act.review.due)}</div>}
    {act.error && <div>{act.error}</div>}
    {act.manual && <div>Manual verification by {stamp(act.manual)}: {act.manual.observation}. Connector still {act.connector_status}. <EvidenceLinks ids={[act.manual.evidence_id]} /></div>}
    {act.receipt != null && <details><summary>{act.status === 'requested' ? 'Request receipt — not confirmation' : 'Stored connector receipt'} · {act.vendor} {time(act.receipt_at)}</summary><pre>{JSON.stringify(act.receipt, null, 2)}</pre></details>}
  </li>
}

export function IncidentWorkflow({ id, canWrite, closed, onDeclared, onChanged }: { id: string; canWrite: boolean; closed: boolean; onDeclared: (id: string | null) => void; onChanged: () => void }) {
  const [row, setRow] = useState<Incident | null>()
  const [error, setError] = useState('')
  const [command, setCommand] = useState('')
  const [busy, setBusy] = useState(false)
  const [evidence, setEvidence] = useState<Record<number, Evidence>>({})
  const [adding, setAdding] = useState(false)
  const [reviewToken, setReviewToken] = useState('')
  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const { data } = await incidentApi.read<Incident | null>(id, signal)
      if (signal?.aborted) return
      if (data) setEvidence(data.evidence_view)
      else if (canWrite && !closed) {
        const result = await casesApi.getEvidence(id)
        if (signal?.aborted) return
        setEvidence(Object.fromEntries(result.data.evidence.map(e => [e.evidence_id, { ...e, type: e.evidence_type }])))
      }
      setRow(data)
      onDeclared(data ? id : null)
    } catch (e) {
      if (!signal?.aborted) {
        setRow(undefined)
        setEvidence({})
        setError(errorDetail(e, 'Incident workflow could not be read'))
      }
    }
  }, [id, canWrite, closed, onDeclared])
  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])
  if ((closed || !canWrite) && row === null) return null
  const form = commands[command]
  const base = `incident-workflow-${id}`
  const read = () => { setError(''); void load() }
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    const payload: Record<string, unknown> = { command }
    setBusy(true); setError('')
    try {
      for (const [key, , kind] of form.fields) {
        const value = String(values.get(key) ?? '').trim()
        if (kind?.startsWith('optional') && !value) continue
        if (key === 'reviewed') payload[key] = reviewToken
        else if (kind === 'time' || kind === 'optionalTime') payload[key] = new Date(`${value}Z`).toISOString()
        else if (kind === 'checkbox') payload[key] = values.has(key)
        else if (kind === 'ids' || kind?.toLowerCase().endsWith('list')) payload[key] = value.split(',').map(s => s.trim()).filter(Boolean).map(s => kind === 'ids' ? Number(s) : s)
        else payload[key] = kind === 'number' ? Number(value) : value
      }
      const { data } = await incidentApi.record<Incident>(id, payload)
      setRow(data); setEvidence(data.evidence_view); setCommand(''); onDeclared(id)
      if (data.closed) onChanged()
    } catch (e) { setError(errorDetail(e, 'Could not record incident decision. Check the fields and refresh.')) }
    finally { setBusy(false) }
  }
  const add = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    setBusy(true); setError('')
    try {
      await casesApi.addEvidence(id, { name: String(values.get('name')), evidence_type: String(values.get('type')), source: String(values.get('source')), description: String(values.get('description')) })
      await load(); setAdding(false)
    } catch (e) { setError(errorDetail(e, 'Could not add case evidence')) }
    finally { setBusy(false) }
  }
  return <section className="case-card incident-workflow" id={base} aria-label="Incident workflow">
    <h3>Incident workflow <button type="button" className="btn" onClick={read} disabled={busy}>Refresh</button></h3>
    {error && <p role="alert">{error}</p>}
    {row === undefined && !error && <p>Reading incident record…</p>}
    {row === null && <p>Not declared. Record confirmation evidence before declaring. This does not send a page.</p>}
    {row && <>
      <ShiftSnapshot row={row} base={base} />
      <div className="ir-details">
      <details id={`${base}-ownership`}>
      <summary>Declaration, assignment and paging</summary>
      <p>Declared by {stamp(row.declaration)} · Initial impact: {row.declaration.impact} <EvidenceLinks ids={row.declaration.evidence} /></p>
      <p>Case assignment: {row.case_assignee || 'Unassigned'} · Original incident lead: {row.lead.name} · Current lead: {row.current_lead.name} · {row.ownership ? <>Ownership accepted by {stamp(row.ownership)}</> : <>{row.ownership_overdue ? 'Acknowledgment overdue' : 'Awaiting acknowledgment'} · due {time(row.ack_due)}</>}</p>
      <p>Initial page: {row.page ? <>{row.page.delivery} · {stamp(row.page)} <EvidenceLinks ids={row.page.evidence} /></> : 'not recorded'}. Backup: {row.backup.name} · Escalation delivery: {row.escalation ? <>{row.escalation.delivery} · {stamp(row.escalation)} · {row.escalation.reason} (initial deadline {time(row.initial_ack_due)}) <EvidenceLinks ids={row.escalation.evidence} /></> : 'not recorded'}.</p>
      {row.sla && <p>Case SLA ({row.sla.health_status}, separate from acknowledgment): response {row.sla.response_completed ? 'recorded' : time(row.sla.response_due)} · resolution {row.sla.resolution_completed ? 'recorded' : time(row.sla.resolution_due)}.</p>}
      </details>
      <details id={`${base}-containment`}>
      <summary>Containment receipts and effect of closure</summary>
      {!row.containments.length && <p>No linked containment approval. Use Vigil’s existing approval queue; a request alone does not confirm the effect.</p>}
      <ul>{row.containments.map((act, i) => <ActLine key={act.id ?? i} act={act} />)}</ul>
      </details>
      <details id={`${base}-tasks`}>
      <summary>Remediation and follow-up tasks</summary>
      <ul>{row.tasks_view.map(task => <li key={task.id}>#{task.id} · {task.kind.replace('_', ' ')}: {task.title} — {task.owner}, {time(task.due)} · {task.completion ? <>attested by {stamp(task.completion)} <EvidenceLinks ids={task.completion.evidence} /></> : `${task.status} (completion not verified)`}</li>)}</ul>
      </details>
      <details id={`${base}-recovery`}>
      <summary>Recovery checks and evidence</summary>
      {row.criteria && <p>Service: {row.criteria.service_check} ({row.criteria.service_person.name}). SOC: {row.criteria.sources.join(', ')}; review {row.criteria.activity} ({row.criteria.soc_person.name}) during {time(row.criteria.start)} – {time(row.criteria.end)}.</p>}
      {(['service', 'soc'] as const).map(role => {
        const check = row.checks[role]
        return <p key={role}>{role === 'soc' ? 'SOC' : 'Service owner'}: {check ? <>{check.result} · {stamp(check)} · {check.observation}{role === 'soc' && ` · Reporting: ${check.reporting.join(', ') || 'none recorded'}`} <EvidenceLinks ids={check.evidence} /></> : 'not checked'}</p>
      })}
      </details>
      <details id={`${base}-handoff`}>
      <summary>Shift brief, open questions and closure</summary>
      <p>Open questions / scope: {row.handoff?.questions ?? row.declaration.questions}</p>
      {row.handoff ? <>
        <p>{row.handoff.receiver.name} · {row.handoff.next_step} by {time(row.handoff.due)} · {row.handoff.accepted ? <>Accepted by {stamp(row.handoff.accepted)}</> : 'awaiting acknowledgment'} <EvidenceLinks ids={row.handoff.evidence} /></p>
        <details><summary>Containment at time of handoff</summary><ul>{row.handoff.containment.map((a, i) => <li key={a.id ?? i}>{a.id ? `${a.id} · ${a.status} · ${disposition[a.disposition]}` : 'Restricted containment'}</li>)}</ul></details>
      </> : <p>No current brief.</p>}
      {row.close_review ? <details><summary>Closure decision and reviewed containment</summary><p>{stamp(row.close_review)} · {row.close_review.decision}</p><ul>{row.close_review.containment.map((act, i) => <ActLine key={act.id ?? i} act={act} />)}</ul></details> : <>
        <h4>{row.blockers.length ? 'What blocks normal closure / next actions' : 'Ready for human closure review'}</h4>
        <ul>{row.blockers.map((b, i) => <li key={i}><b>{b.reason}</b> — {b.owner}{b.due && <>, due {time(b.due)}</>}{b.next_step && ` · ${b.next_step}`}</li>)}</ul>
      </>}
      </details>
      </div>
    </>}
    {(row !== undefined && canWrite && !closed && !row?.closed) && <>
      <label>Record operator action <select value={command} disabled={busy} onChange={e => { setCommand(e.target.value); setReviewToken(row?.review_token ?? ''); setError('') }}>
        <option value="">Choose…</option>
        {Object.entries(commands).filter(([key]) => row ? key !== 'declare' : key === 'declare').map(([key, item]) => <option key={key} value={key} disabled={key === 'close' && !!row?.blockers.length}>{item.label}</option>)}
      </select></label>
      {form && <form key={command} onSubmit={submit}>
        {command === 'close' && row && <ul>{row.containments.map((act, i) => <li key={act.id ?? i}>{act.target}: <b>{disposition[act.disposition]}</b>{act.until && <> · {time(act.until)}</>}</li>)}</ul>}
        {form.fields.map(([key, label, kind, choices]) => <label key={key}>{label}{' '}
          {kind === 'select' || kind === 'act' ? <select name={key} required>{kind === 'act' && <option value="">Choose…</option>}{(choices ?? (row?.containments ?? []).flatMap(a => a.id ? [a.id] : [])).map(value => <option key={value}>{value}</option>)}</select> :
            <input name={key} required={kind !== 'checkbox' ? !kind?.startsWith('optional') : key === 'reviewed'} type={kind === 'checkbox' || kind === 'number' ? kind : 'text'} placeholder={kind?.toLowerCase().endsWith('time') ? 'YYYY-MM-DDTHH:mm' : undefined} />}
        </label>)}
        <button className="btn primary" disabled={busy || (command === 'close' && (reviewToken !== row?.review_token || !!row?.blockers.length))}>{form.label}</button>
        {command === 'close' && reviewToken !== row?.review_token && <p>Facts changed. Choose another action, then choose Review and close again to review the new preview.</p>}
      </form>}
      <button className="btn" disabled={busy} type="button" onClick={() => setAdding(!adding)}>{adding ? 'Cancel evidence entry' : 'Add case evidence'}</button>
      {adding && <form onSubmit={add}>
        <label>Name <input name="name" required /></label>
        <label>Evidence type <select name="type"><option value="note">Analyst observation</option><option value="containment_receipt">Containment receipt</option><option value="incident_manual_containment">Independent manual containment verification</option></select></label>
        <label>Source <input name="source" required /></label>
        <label>Observed facts / receipt reference <textarea name="description" required /></label>
        <button className="btn" disabled={busy}>Save evidence to case</button>
      </form>}
    </>}
    {Object.keys(evidence).length > 0 && <details className="ir-evidence"><summary>Case evidence ({Object.keys(evidence).length})</summary>{Object.entries(evidence).map(([key, e]) => <details key={key} id={`incident-evidence-${key}`}><summary>#{key} · {e.name} · {e.type}</summary><p>{e.source} · {e.description}</p></details>)}</details>}
  </section>
}
