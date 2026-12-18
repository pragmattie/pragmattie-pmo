// The decision log (item 8.2): every decision taken about a request or project, by a person or an
// agent, newest first, so "who decided this, when, on what" has one answer. The API reads each
// decision from the record it lives in (the audit table) and maps it to one shape; nothing here
// can change a decision. The Audit page stays the raw record.

import type { LocationQuery, LocationQueryRaw } from 'vue-router'

import { apiFetch } from './api'
import { call } from './risks'

export type ActorKind = 'person' | 'agent' | 'simulated' | 'v1'

// What the record behind a decision holds: for an agent, its inputs, output, model, tokens and
// cost; for a person, what changed.
export interface DecisionRecord {
  inputs: unknown
  output: unknown
  changes: unknown
  model: string | null
  prompt_version: string | null
  input_tokens: number | null
  output_tokens: number | null
  cost_usd: string | null
}

export interface Decision {
  when: string
  kind: string
  kind_title: string
  // What was decided, in plain words.
  summary: string
  subject_type: string
  subject_id: string
  subject_title: string
  project_id: number | null
  project_name: string | null
  request_id: number | null
  actor: string
  actor_kind: ActorKind
  // The person's role (item 11.5); null for anyone else.
  actor_role: string | null
  outcome: string
  reason: string | null
  // Where the decision is recorded: `audit:<row id>`.
  source_ref: string
  record: DecisionRecord
}

export interface Choice {
  id: string
  title: string
}

export interface ProjectChoice {
  id: number
  name: string
}

export interface DecisionPage {
  items: Decision[]
  total: number
  limit: number
  offset: number
  // The values the filter lists offer: every kind, the outcomes and the projects the reader may
  // see.
  kinds: Choice[]
  outcomes: Choice[]
  projects: ProjectChoice[]
  // The decision asked for with `ref`, when it is on this page (then `offset` is its page's);
  // null, with `ref_found` false, when it isn't in the reader's view under these filters.
  ref: string | null
  ref_found: boolean
}

export interface DecisionFilters {
  project: number | null
  kind: string | null
  who: ActorKind | null
  outcome: string | null
  date_from: string | null
  date_to: string | null
}

export const NO_FILTERS: DecisionFilters = {
  project: null,
  kind: null,
  who: null,
  outcome: null,
  date_from: null,
  date_to: null,
}

export const ACTOR_KINDS: { title: string; value: ActorKind }[] = [
  { title: 'A person', value: 'person' },
  { title: 'An agent', value: 'agent' },
  { title: 'Simulated client or reviewer', value: 'simulated' },
  { title: 'v1 governance', value: 'v1' },
]

const WHO_IDS = ACTOR_KINDS.map((a) => a.value) as string[]
const DATE = /^\d{4}-\d{2}-\d{2}$/
const SLUG = /^[a-z0-9_]{1,64}$/

function one(value: LocationQuery[string]): string | null {
  const first = Array.isArray(value) ? value[0] : value
  return typeof first === 'string' && first !== '' ? first : null
}

// The filters a page address holds, so Back and a bookmark keep them. Anything unknown is ignored.
export function filtersFromQuery(query: LocationQuery): DecisionFilters {
  const project = Number(one(query.project))
  const kind = one(query.kind)
  const who = one(query.who)
  const outcome = one(query.outcome)
  const from = one(query.date_from)
  const to = one(query.date_to)
  return {
    project: Number.isInteger(project) && project > 0 ? project : null,
    kind: kind && SLUG.test(kind) ? kind : null,
    who: who && WHO_IDS.includes(who) ? (who as ActorKind) : null,
    outcome: outcome && SLUG.test(outcome) ? outcome : null,
    date_from: from && DATE.test(from) ? from : null,
    date_to: to && DATE.test(to) ? to : null,
  }
}

// The filters as a page address's query (and the API's): only those that are set.
export function filtersToQuery(filters: DecisionFilters): Record<string, string> {
  const query: Record<string, string> = {}
  if (filters.project !== null) query.project = String(filters.project)
  if (filters.kind) query.kind = filters.kind
  if (filters.who) query.who = filters.who
  if (filters.outcome) query.outcome = filters.outcome
  if (filters.date_from) query.date_from = filters.date_from
  if (filters.date_to) query.date_to = filters.date_to
  return query
}

export function sameQuery(a: LocationQueryRaw, b: LocationQueryRaw): boolean {
  return JSON.stringify(Object.entries(a).sort()) === JSON.stringify(Object.entries(b).sort())
}

// Who decided, labelled so a simulated answer or an imported v1 decision is never taken for a
// person's: "Dana Sponsor (sponsor)", "Risk agent (agent)", "Simulated client (simulated)",
// "v1 governance". A person is named with their role (item 11.5).
export function actorText(row: Pick<Decision, 'actor' | 'actor_kind' | 'actor_role'>): string {
  if (row.actor_kind === 'person') {
    return row.actor_role ? `${row.actor} (${row.actor_role.replace(/_/g, ' ')})` : row.actor
  }
  if (row.actor_kind === 'v1') return 'v1 governance'
  return `${row.actor} (${row.actor_kind})`
}

export const ACTOR_COLORS: Record<ActorKind, string> = {
  person: 'primary',
  agent: 'secondary',
  simulated: 'warning',
  v1: 'grey',
}

// Where the subject lives in the app, or null when it has no page of its own.
export function subjectLink(row: Decision) {
  const project = row.project_id
  switch (row.subject_type) {
    case 'request':
    case 'project_request':
      return { name: 'request', params: { id: row.subject_id } }
    case 'risk':
      return project === null
        ? null
        : { name: 'risks', query: { project: String(project), risk: row.subject_id } }
    case 'status_report':
      return project === null
        ? null
        : { name: 'status-reports', params: { id: project }, query: { report: row.subject_id } }
    case 'closure_report':
    case 'lesson':
      return project === null ? null : { name: 'closure-report', params: { id: project } }
    default:
      if (project !== null) return { name: 'project', params: { id: project } }
      if (row.request_id !== null) return { name: 'request', params: { id: row.request_id } }
      return null
  }
}

// The record behind a decision, as label and value pairs, in the order a reader checks it. An
// agent's shows its inputs, output, model, tokens and cost; a person's shows their reason and what
// changed.
export function recordFields(row: Decision): [string, string][] {
  const r = row.record
  const fields: [string, string][] = [
    ['Who', actorText(row)],
    ['Outcome', row.outcome],
    ['Reason', recorded(row.reason)],
  ]
  if (row.actor_kind === 'agent') {
    const tokens = (value: number | null) => (value === null ? '—' : String(value))
    fields.push(
      ['Inputs', recorded(r.inputs)],
      ['Output', recorded(r.output)],
      ['Model', recorded(r.model)],
      ['Prompt version', recorded(r.prompt_version)],
      ['Input tokens', tokens(r.input_tokens)],
      ['Output tokens', tokens(r.output_tokens)],
      ['Cost (USD)', recorded(r.cost_usd)],
    )
  } else {
    fields.push(['What changed', recorded(r.changes)], ['Recorded', recorded(r.output)])
  }
  fields.push(['Source', row.source_ref])
  return fields
}

// A recorded value as text: JSON pretty-printed, or a dash when empty.
export function recorded(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}

export const PAGE_SIZE = 50
export const NOT_IN_VIEW = "That decision isn't in your view"

// The decision a link asks to open (`?ref=audit:41`), or null when none or not a ref.
export function refFromQuery(query: LocationQuery): string | null {
  const value = query.ref
  const ref = Array.isArray(value) ? value[0] : value
  return typeof ref === 'string' && /^[a-z_]{1,64}:\d{1,18}$/.test(ref) ? ref : null
}

function params(filters: DecisionFilters): URLSearchParams {
  return new URLSearchParams(filtersToQuery(filters))
}

// The CSV export of the current filter (every row, not one page).
export function csvPath(filters: DecisionFilters): string {
  const query = params(filters).toString()
  return `/api/v1/decisions.csv${query ? `?${query}` : ''}`
}

export const decisionApi = {
  // With `ref` (a decision's `source_ref`), the API answers with the page holding it instead.
  list: (filters: DecisionFilters, page: number, perPage = PAGE_SIZE, ref: string | null = null) => {
    const query = params(filters)
    query.set('limit', String(perPage))
    query.set('offset', String((page - 1) * perPage))
    if (ref) query.set('ref', ref)
    return call<DecisionPage>(`/api/v1/decisions?${query.toString()}`)
  },
  // The CSV of the current filter, fetched with the session so the API checks access, then
  // handed to the browser as a file.
  async download(filters: DecisionFilters): Promise<void> {
    const response = await apiFetch(csvPath(filters))
    if (!response.ok) throw new Error('The export failed. Please try again.')
    const url = URL.createObjectURL(await response.blob())
    const link = document.createElement('a')
    link.href = url
    link.download = 'decisions.csv'
    link.click()
    URL.revokeObjectURL(url)
  },
}
