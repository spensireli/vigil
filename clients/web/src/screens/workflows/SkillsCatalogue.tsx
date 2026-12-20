import { useMemo, useState } from 'react'
import { Icon } from '../../shared/icons'
import { EmptyState, Popup, Select, TextInput } from '../../shared/ui'
import type { Skill } from '../../data/appData'
import { skillsApi } from '../../services/skillsApi'
import { SkillDeleteModal } from './SkillDrawer'
import { SkillLibraryDialog } from './SkillLibraryDialog'
import './skillsCatalogue.css'

type View = 'installed' | 'sources'
type Filter = 'all' | 'added' | 'bundled' | 'held'
type Source = { id: string; skills: Skill[] }
type Check = { kind: 'checking' } | { kind: 'failed' } | { kind: 'done'; at: Date; changed: number; available: number }

const FILTERS: { value: Filter; label: string }[] = [
  { value: 'all', label: 'All skills' },
  { value: 'added', label: 'Added' },
  { value: 'bundled', label: 'Built in' },
  { value: 'held', label: 'Held' },
]

function bySource(skills: Skill[]): Source[] {
  const grouped = new Map<string, Skill[]>()
  for (const skill of skills) {
    const lib = skill.library
    if (!lib) continue
    const id = JSON.stringify([lib.label, lib.ref, lib.path])
    const group = grouped.get(id)
    if (group) group.push(skill)
    else grouped.set(id, [skill])
  }
  return Array.from(grouped, ([id, skills]) => ({ id, skills }))
}

function skillOrigin(skill: Skill) {
  return skill.library?.label ?? (skill.bundled ? 'Built in' : skill.managed ? 'Managed in Git' : 'Local')
}

interface Props {
  rows: Skill[]
  canWrite: boolean
  managed: boolean
  onAdd: () => void
  onOpenSkill: (skill: Skill) => void
  onOpenSource: (skills: Skill[]) => void
  onDeleteSkill: (skill: Skill) => void
  onChanged: () => void
}

export function SkillsCatalogue({ rows, canWrite, managed, onAdd, onOpenSkill, onOpenSource, onDeleteSkill, onChanged }: Props) {
  const [view, setView] = useState<View>('installed')
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  const [checks, setChecks] = useState<Record<string, Check>>({})
  const [reviewing, setReviewing] = useState<Source | null>(null)
  const [deleting, setDeleting] = useState<Source | null>(null)
  const sources = useMemo(() => bySource(rows), [rows])
  const needle = query.trim().toLowerCase()
  const visible = rows.filter((s) => {
    if (filter === 'held' && !s.held) return false
    if (filter === 'bundled' && !s.bundled) return false
    if (filter === 'added' && s.bundled) return false
    return !needle || [s.name, s.desc, skillOrigin(s)].some((field) => field.toLowerCase().includes(needle))
  })
  const held = rows.filter((skill) => skill.held).length
  const canManage = canWrite && !managed
  const matching = new Set(visible.map((skill) => skill.id))
  const narrowed = !!needle || filter !== 'all'
  const standalone = rows.filter((skill) => !skill.library)
  const standaloneGroups = [
    { title: 'Built-in skills', skills: standalone.filter((skill) => skill.bundled) },
    { title: 'Local skills', skills: standalone.filter((skill) => !skill.bundled && !skill.managed) },
    { title: 'Git-managed skills', skills: standalone.filter((skill) => !skill.bundled && skill.managed) },
  ]
  const rowActions = { canManage, onOpenSkill, onDeleteSkill }

  const forgetCheck = (id: string) => setChecks((current) => {
    const next = { ...current }
    delete next[id]
    return next
  })

  // Read-only. Compare installed content, not just the repo's head commit.
  const check = async ({ id, skills }: Source) => {
    setChecks((state) => ({ ...state, [id]: { kind: 'checking' } }))
    try {
      const preview = await skillsApi.libraryPreview(skills[0].name)
      const changed = preview.changed.length + preview.gone.length
      const available = preview.new.filter((skill) => !skill.problem).length
      setChecks((state) => ({ ...state, [id]: { kind: 'done', at: new Date(), changed, available } }))
    } catch {
      setChecks((state) => ({ ...state, [id]: { kind: 'failed' } }))
    }
  }

  return (
    <div className="sk-catalogue">
      <div className="sk-catalogue-nav">
        <div className="sk-catalogue-switch" role="group" aria-label="Skills view">
          <button type="button" aria-pressed={view === 'installed'} onClick={() => setView('installed')}>
            Installed <span>{rows.length}</span>
          </button>
          <button type="button" aria-pressed={view === 'sources'} onClick={() => setView('sources')}>
            Sources <span>{sources.length}</span>
          </button>
        </div>
        {view === 'installed' && held > 0 && (
          <button type="button" className="btn ghost sk-attention" onClick={() => { setQuery(''); setFilter('held') }}>
            <Icon name="alert" size={14} /> {held} held
          </button>
        )}
      </div>
      {view === 'installed' ? (
        <>
          <div className="sk-catalogue-tools">
            <div className="sk-catalogue-search">
              <Icon name="search" size={15} />
              <TextInput type="search" aria-label="Search skills" placeholder="Search skills…" value={query} onChange={(event) => setQuery(event.target.value)} />
            </div>
            <div className="sk-catalogue-filter">
              <Select label="Filter skills" value={filter} options={FILTERS} onSelect={(value) => setFilter(value as Filter)} />
            </div>
          </div>
          {visible.length === 0 ? (
            <EmptyState compact icon={rows.length ? 'search' : 'folder'} title={rows.length ? 'No matching skills' : 'No skills installed'}
              body={rows.length ? 'Try another search or filter.' : 'Add a skill from a file or Git repository.'}
              primary={!rows.length && canManage ? { label: 'Add skills', onClick: onAdd, icon: 'plus' } : undefined} />
          ) : (
            <div className="sk-installed-groups">
              {sources.map(({ id, skills }) => {
                const lib = skills[0].library!
                return (
                  <InstalledGroup
                    key={JSON.stringify([id, narrowed])}
                    title={lib.label}
                    context={[lib.ref, lib.path].filter(Boolean).join(' · ')}
                    icon="link"
                    skills={skills}
                    matching={matching}
                    expanded={narrowed}
                    {...rowActions}
                  />
                )
              })}
              {standaloneGroups.map(({ title, skills }) => (
                <InstalledGroup
                  key={JSON.stringify([title, narrowed])}
                  title={title}
                  icon="folder"
                  skills={skills}
                  matching={matching}
                  expanded={narrowed}
                  {...rowActions}
                />
              ))}
            </div>
          )}
        </>
      ) : (
        <>
          <div className="sk-source-head">
            <p>Git repositories behind your installed skills. Checking a source does not install or change anything.</p>
            {canManage && <button type="button" className="btn ghost" onClick={onAdd}><Icon name="plus" size={14} /> Add from source</button>}
          </div>
          {sources.length > 0 ? (
            <ul className="sk-catalogue-list" aria-label="Skill sources">
              {sources.map((source) => {
                const lib = source.skills[0].library!
                const checked = checks[source.id]
                const updates = checked?.kind === 'done' ? checked.changed : 0
                return (
                  <li className="sk-catalogue-row sk-source-row" key={source.id}>
                    <button type="button" className="sk-catalogue-item" aria-label={`Open source ${lib.label}${lib.path ? `/${lib.path}` : ''}`} onClick={() => onOpenSource(source.skills)}>
                      <span className="sk-catalogue-icon"><Icon name="link" size={16} /></span>
                      <span className="sk-catalogue-label">
                        <strong>{lib.label}</strong>
                        <span className="sk-catalogue-detail">{[lib.ref || 'Default branch', lib.path, `${source.skills.length} installed`].filter(Boolean).join(' · ')}</span>
                      </span>
                    </button>
                    <span className="sk-source-state" role="status">
                      {checked?.kind === 'failed' ? <span className="sk-attention">Couldn’t check</span> : null}
                      {checked?.kind === 'checking' ? <span>Checking…</span> : null}
                      {checked?.kind === 'done' && <>
                        <span className={updates ? 'sk-attention' : undefined}>{updates ? `${updates} to review` : 'No installed changes'}{checked.available > 0 ? ` · ${checked.available} available` : ''}</span>
                        <time dateTime={checked.at.toISOString()}>Checked {checked.at.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}</time>
                      </>}
                      {!checked && <span>Not checked here</span>}
                    </span>
                    {canManage && <div className="sk-source-actions">
                      <button type="button" className="btn ghost" disabled={checked?.kind === 'checking'} onClick={() => void check(source)}><Icon name="refresh" size={14} /> Check now</button>
                      {checked?.kind === 'done' && (checked.changed > 0 || checked.available > 0) && (
                        <button type="button" className="btn ghost" onClick={() => setReviewing(source)}>Review changes</button>
                      )}
                      <button type="button" className="btn ghost icon" title="Delete source" aria-label={`Delete source ${lib.label}${lib.path ? `/${lib.path}` : ''}`} onClick={() => setDeleting(source)}>
                        <Icon name="trash" size={15} />
                      </button>
                    </div>}
                  </li>
                )
              })}
            </ul>
          ) : (
            <>
              <EmptyState compact icon="link" title="No skill sources yet" body="Install a skill from a Git repo to see its source here. File uploads and built-in skills don’t have an upstream source." />
              <SourcePreview />
            </>
          )}
          <p className="sk-source-note">Local preview: checks are manual. Saving a source without installing a skill and scheduling checks are not enabled.</p>
        </>
      )}
      {deleting && (
        <SkillDeleteModal
          skill={deleting.skills[0]}
          wholeLibrary
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            forgetCheck(deleting.id)
            setDeleting(null)
            onChanged()
          }}
        />
      )}
      {reviewing && (
        <SkillLibraryDialog
          name={reviewing.skills[0].name}
          label={reviewing.skills[0].library!.label}
          onClose={() => setReviewing(null)}
          onUpdated={() => { forgetCheck(reviewing.id); setReviewing(null); onChanged() }}
        />
      )}
    </div>
  )
}

type RowActions = Pick<Props, 'onOpenSkill' | 'onDeleteSkill'> & { canManage: boolean }

function InstalledGroup({ title, context, icon, skills, matching, expanded, ...actions }: RowActions & {
  title: string
  context?: string
  icon: 'folder' | 'link'
  skills: Skill[]
  matching: Set<string>
  expanded: boolean
}) {
  const shown = skills.filter((skill) => matching.has(skill.id))
  if (!shown.length) return null
  const held = shown.filter((skill) => skill.held).length
  return (
    <details className="sk-installed-group" open={expanded}>
      <summary>
        <Icon name="chevR" size={14} />
        <span className="sk-catalogue-icon"><Icon name={icon} size={16} /></span>
        <span className="sk-catalogue-label">
          <strong>{title}</strong>
          {context && <span className="sk-catalogue-detail">{context}</span>}
        </span>
        {held > 0 && <span className="chip sk-attention">{held} held</span>}
        <span className="sk-group-count">
          {shown.length === skills.length ? `${skills.length} ${skills.length === 1 ? 'skill' : 'skills'}` : `${shown.length} of ${skills.length} skills`}
        </span>
      </summary>
      <SkillRows skills={shown} label={title} {...actions} />
    </details>
  )
}

function SkillRows({ skills, label, canManage, onOpenSkill, onDeleteSkill }: RowActions & { skills: Skill[]; label: string }) {
  return (
    <ul className="sk-catalogue-list" aria-label={label}>
      {skills.map((skill) => (
        <li className="sk-catalogue-row" key={skill.id}>
          <button type="button" className="sk-catalogue-item" onClick={() => onOpenSkill(skill)} aria-label={`Open skill ${skill.name}`}>
            <span className="sk-catalogue-icon"><Icon name="folder" size={16} /></span>
            <span className="sk-catalogue-label">
              <strong>{skill.name}</strong>
              <span className="sk-catalogue-description" title={skill.desc}>{skill.desc}</span>
            </span>
            {skill.held && <span className="chip sk-attention">Held</span>}
            <Icon name="chevR" size={14} />
          </button>
          {canManage && !skill.bundled && (
            <button type="button" className="btn ghost icon sk-catalogue-delete" title={`Delete ${skill.name}`} aria-label={`Delete ${skill.name}`} onClick={() => onDeleteSkill(skill)}>
              <Icon name="trash" size={15} />
            </button>
          )}
        </li>
      ))}
    </ul>
  )
}

function SourcePreview() {
  const [checked, setChecked] = useState(false)
  const [review, setReview] = useState(false)
  return (
    <section className="sk-source-preview" aria-label="Example source">
      <div className="sk-source-preview-head"><span className="chip">Example · not connected</span></div>
      <div className="sk-catalogue-list">
        <div className="sk-catalogue-row sk-source-row">
          <div className="sk-catalogue-item">
            <span className="sk-catalogue-icon"><Icon name="link" size={16} /></span>
            <span className="sk-catalogue-label"><strong>example-org/team-skills</strong><span className="sk-catalogue-detail">Claude marketplace · main · 2 installed</span></span>
          </div>
          <span className="sk-source-state" role="status">{checked ? <><span className="sk-attention">1 update available</span><span>Example check completed</span></> : 'Not checked'}</span>
          <div className="sk-source-actions">
            <button type="button" className="btn ghost" onClick={() => setChecked(true)}><Icon name="refresh" size={14} /> Check example</button>
            {checked && <button type="button" className="btn ghost" onClick={() => setReview(true)}>Review example</button>}
          </div>
        </div>
      </div>
      {review && (
        <Popup open onClose={() => setReview(false)} title="Review update · example" width={460}>
          <p className="text-sm text-tx-2 mb-4">This is a sample review. No remote source was read and nothing was installed.</p>
          <div className="sk-catalogue-list">
            <div className="sk-preview-change"><strong>case-summary-style</strong><span>Changed · adds a timeline section to case summaries.</span></div>
          </div>
          <div className="flex justify-end mt-4"><button type="button" className="btn ghost" onClick={() => setReview(false)}>Close</button></div>
        </Popup>
      )}
    </section>
  )
}
