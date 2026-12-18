// The risk register's shapes, API calls and the pure helpers the Risks page uses. Score and band
// always come from the API (the risk policy); the web never works them out.

import { apiFetch } from './api'

export type Kind = 'threat' | 'opportunity'
export type Category = 'ai' | 'project'
export type Objective = 'schedule' | 'cost' | 'quality'
export type Status = 'proposed' | 'open' | 'accepted' | 'closed' | 'rejected'

export interface Risk {
  id: number
  project_id: number
  kind: Kind
  title: string
  cause: string
  effect: string
  category: Category
  objectives: Objective[]
  probability: number | null
  impact: number | null
  score: number | null
  band: string | null
  response: string
  response_plan: string
  owner_user_id: number | null
  // The owner's name from the API, deactivated people included.
  owner_name?: string | null
  status: Status
  needs_judgement: boolean
  // Ticked to show the risk (its title and response, never its score) in the client's proposal.
  show_in_proposal: boolean
  source: string
  // The role an open risk is escalated to and the band that sent it there; empty once it is
  // accepted, rejected or closed.
  escalated_to: string | null
  escalated_band: string | null
  // When an accepted risk is next looked at.
  review_date: string | null
  // The risk agent's suggested score, kept apart from the real one: the risk's probability and
  // impact stay empty until a person (or the orchestrator's window, for a Low one) applies it.
  suggested_probability?: number | null
  suggested_impact?: number | null
  suggested_probability_reason?: string | null
  suggested_impact_reason?: string | null
  suggested_model?: string | null
  suggested_audit_id?: number | null
  version: number
  created_at: string
  updated_at: string
}

// A risk in the signed-in role's escalations list, from any project.
export interface EscalatedRisk extends Risk {
  project_name: string
}

export interface Page<T> {
  items: T[]
  total: number
  limit: number
  offset: number
}

export interface HeatCell {
  probability: number
  impact: number
  band: string
  count: number
}

export interface Heatmap {
  kind: Kind | null
  cells: HeatCell[]
  // Each band's open count and the role it escalates to (from the risk policy).
  bands: { band: string; count: number; owner_role: string }[]
  unscored: number
}

export interface HistoryEntry {
  id: number
  version: number
  action: string
  actor_user_id: number | null
  actor_name: string | null
  // The person's role, so a decision reads "by {name} ({role})" (item 11.5).
  actor_role?: string | null
  before: Record<string, unknown> | null
  after: Record<string, unknown> | null
  created_at: string
}

export interface Project {
  id: number
  name: string
  // `imported` from another product's record (item 8.5): its register is read-only.
  origin?: 'native' | 'imported'
}

export interface Person {
  id: number
  display_name: string
}

export interface RiskTemplate {
  id: string
  kind: Kind
  category: Category
  title: string
  response: string
}

// What a person fills in to add or edit a risk.
export interface RiskInput {
  kind: Kind
  title: string
  cause: string
  effect: string
  category: Category
  objectives: Objective[]
  probability: number | null
  impact: number | null
  response: string
  response_plan: string
  owner_user_id: number | null
  needs_judgement: boolean
  show_in_proposal: boolean
}

export interface Filters {
  status: Status | null
  band: string | null
  category: Category | null
  kind: Kind | null
  // One heat map cell, set by clicking it.
  probability: number | null
  impact: number | null
}

export const NO_FILTERS: Filters = {
  status: null,
  band: null,
  category: null,
  kind: null,
  probability: null,
  impact: null,
}

export const LEVELS = [1, 2, 3, 4, 5] as const

// One level of the risk policy's probability or impact scale (`GET /api/v1/risk-policy/scales`).
export interface ScaleLevel {
  level: number
  label: string
  definition: string
}

export interface RiskScales {
  probability: ScaleLevel[]
  impact: ScaleLevel[]
}

// A scale's levels as list items, "3 Medium" with its definition beneath; bare 1 to 5 until the
// scales have loaded.
export function scaleItems(
  levels: ScaleLevel[] | undefined,
): { title: string; value: number; props?: { subtitle: string } }[] {
  if (!levels?.length) return LEVELS.map((level) => ({ title: String(level), value: level }))
  return levels.map((l) => ({
    title: `${l.level} ${l.label}`,
    value: l.level,
    props: { subtitle: l.definition },
  }))
}

// The chosen level's definition, as help text under the field.
export function scaleHint(levels: ScaleLevel[] | undefined, value: number | null): string {
  return levels?.find((l) => l.level === value)?.definition ?? ''
}
export const STATUSES: Status[] = ['proposed', 'open', 'accepted', 'closed', 'rejected']
export const KINDS: Kind[] = ['threat', 'opportunity']
export const CATEGORIES: Category[] = ['ai', 'project']
export const OBJECTIVES: Objective[] = ['schedule', 'cost', 'quality']
export const RESPONSES_BY_KIND: Record<Kind, string[]> = {
  threat: ['avoid', 'reduce', 'share', 'accept'],
  opportunity: ['pursue', 'increase', 'share', 'accept'],
}

// Shown on every risk the risk agent proposed, so a person knows to decide on it.
export const AGENT_PROPOSAL = 'Agent proposal'

export function isAgentProposal(risk: Pick<Risk, 'source'>): boolean {
  return risk.source === 'agent'
}

export interface RiskProposal {
  kind: Kind
  category: Category
  title: string
  probability: number | null
  impact: number | null
  response: string
  needs_judgement: boolean
  reason: string
}

export interface RiskSuggestion {
  mode: 'shadow' | 'enforce'
  dry_run: boolean
  proposals: RiskProposal[]
  dropped: { index: number; title: string | null; reason: string }[]
  saved: Risk[]
}

// What a person sees after the risk agent runs.
export function suggestionMessage(result: RiskSuggestion): string {
  const count = result.proposals.length
  const risks = count === 1 ? '1 risk' : `${count} risks`
  if (!count) return 'The risk agent found no new risks to suggest.'
  if (result.mode === 'shadow') {
    return `The risk agent suggested ${risks} (shadow mode, so nothing was saved): ${result.proposals
      .map((p) => p.title)
      .join('; ')}.`
  }
  return `The risk agent proposed ${risks}. Each is marked "${AGENT_PROPOSAL}": open or reject it.`
}

export const SUGGESTED_BY_AGENT = 'Suggested by the risk agent'

export interface AgentSuggestion {
  probability: number
  impact: number
  probabilityReason: string
  impactReason: string
  model: string
}

// The risk agent's suggested score, shown only while the risk is proposed and has one. Never on a
// risk that needs a person's judgement: a person scores that one, with no agent score beside it.
export function agentSuggestion(risk: Risk): AgentSuggestion | null {
  if (risk.status !== 'proposed' || risk.needs_judgement) return null
  const { suggested_probability: probability, suggested_impact: impact } = risk
  if (probability == null || impact == null) return null
  return {
    probability,
    impact,
    probabilityReason: risk.suggested_probability_reason ?? '',
    impactReason: risk.suggested_impact_reason ?? '',
    model: risk.suggested_model ?? '',
  }
}

// The risk as the person's edit form should start for "Use this score": the agent's probability
// and impact filled in. Nothing is saved until the person saves the form.
export function withSuggestedScore(risk: Risk): Risk {
  const suggestion = agentSuggestion(risk)
  if (!suggestion) return risk
  return { ...risk, probability: suggestion.probability, impact: suggestion.impact }
}

export const NEEDS_JUDGEMENT = "Needs a person's judgement"
export const NOT_SCORED = 'Not scored yet'
export const CONFLICT_MESSAGE =
  'Someone changed this risk after you opened it. The latest version is shown below; ' +
  'check it and make your change again.'

const LABELS: Record<string, string> = {
  ai: 'AI',
  project: 'Project',
  threat: 'Threat',
  opportunity: 'Opportunity',
}

// Accepting a risk needs a reason at least this long (the API checks it too).
export const MIN_ACCEPT_REASON = 20

// How senior a role is when accepting a risk, as in the API (app/authz.py): a role may accept a
// band whose owner ranks at or below it. The web only uses this to hide buttons.
const ROLE_RANK: Record<string, number> = { project_manager: 1, sponsor: 2 }

// Whether a role may accept a risk in `band`, given each band's owner from the heat map.
export function mayAcceptBand(
  role: string | undefined,
  band: string | null,
  bands: Heatmap['bands'],
): boolean {
  const owner = bands.find((b) => b.band === band)?.owner_role
  if (!role || !owner || !(owner in ROLE_RANK)) return false
  return (ROLE_RANK[role] ?? 0) >= ROLE_RANK[owner]
}

// The Accept button: an open, scored risk, a role holding risk:accept, at or above the band's owner.
export function canAcceptRisk(
  risk: Pick<Risk, 'status' | 'score' | 'band'>,
  role: string | undefined,
  holdsAccept: boolean,
  bands: Heatmap['bands'],
): boolean {
  return (
    holdsAccept &&
    risk.status === 'open' &&
    risk.score !== null &&
    mayAcceptBand(role, risk.band, bands)
  )
}

// Whether a role may close an escalated risk or move it to a lower band: only a role holding
// risk:accept at or above the escalation owner (the API's escalation hold). A risk that isn't
// escalated holds nobody back.
export function mayClearEscalation(
  risk: Pick<Risk, 'escalated_to' | 'escalated_band'>,
  role: string | undefined,
  holdsAccept: boolean,
  bands: Heatmap['bands'],
): boolean {
  if (!risk.escalated_to) return true
  return holdsAccept && mayAcceptBand(role, risk.escalated_band, bands)
}

// What a person who can't clear an escalation sees in place of Close risk.
export function escalationLine(risk: Pick<Risk, 'escalated_to'>): string {
  const owner = label(risk.escalated_to ?? 'owner').toLowerCase()
  return `Escalated to the ${owner}: only the ${owner} can accept or close it`
}

// A rejected risk is final: the API refuses any change to it.
export function canEditRisk(risk: Pick<Risk, 'status'>): boolean {
  return risk.status !== 'rejected'
}

// A PATCH may close an open or accepted risk; other moves have their own routes.
export function canCloseRisk(risk: Pick<Risk, 'status'>): boolean {
  return risk.status === 'open' || risk.status === 'accepted'
}

// Who made a past decision: "{name} ({role})", or "the system" when no person did (item 11.5).
export function actorText(entry: Pick<HistoryEntry, 'actor_name' | 'actor_role'>): string {
  if (!entry.actor_name) return 'the system'
  return entry.actor_role
    ? `${entry.actor_name} (${label(entry.actor_role).toLowerCase()})`
    : entry.actor_name
}

// The hint over Open and Reject on a proposed risk (item 11.5).
export const OPEN_OR_REJECT_HINT =
  'Open it to track it, or reject it with a reason. Opening is final: an open risk can be ' +
  'closed, not rejected.'

export function label(value: string): string {
  return LABELS[value] ?? value.charAt(0).toUpperCase() + value.slice(1).replace(/_/g, ' ')
}

// The theme colour for a band (`band-low`, `band-medium`, `band-high` in the Vuetify theme).
export function bandColor(band: string | null | undefined): string {
  return band ? `band-${band.toLowerCase().replace(/[^a-z0-9]+/g, '-')}` : 'grey'
}

// What the score column shows: a number, or why there isn't one.
export function scoreText(risk: Pick<Risk, 'score' | 'needs_judgement'>): string {
  if (risk.score !== null) return String(risk.score)
  return risk.needs_judgement ? NEEDS_JUDGEMENT : NOT_SCORED
}

// The heat map as rows, highest impact first, each row probability 1 to 5. A missing cell is
// shown empty with no band.
export function heatGrid(cells: HeatCell[]): HeatCell[][] {
  const byKey = new Map(cells.map((cell) => [`${cell.probability}:${cell.impact}`, cell]))
  return [...LEVELS].reverse().map((impact) =>
    LEVELS.map(
      (probability) =>
        byKey.get(`${probability}:${impact}`) ?? { probability, impact, band: '', count: 0 },
    ),
  )
}

// What a probability and impact would score (probability x impact), with the band the API's risk
// policy gives that heat map cell. A preview only: the API works out the saved score and band.
export function scorePreview(
  cells: HeatCell[],
  probability: number | null,
  impact: number | null,
): { score: number; band: string | null } | null {
  if (probability === null || impact === null) return null
  const cell = cells.find((c) => c.probability === probability && c.impact === impact)
  return { score: probability * impact, band: cell?.band || null }
}

export function openTotal(heatmap: Heatmap | null): number {
  if (!heatmap) return 0
  return heatmap.bands.reduce((sum, band) => sum + band.count, 0) + heatmap.unscored
}

// The query string for one page of the register.
export function listQuery(filters: Filters, page: number, perPage: number): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(filters)) {
    if (value !== null && value !== '') params.set(key, String(value))
  }
  params.set('limit', String(perPage))
  params.set('offset', String((page - 1) * perPage))
  return params.toString()
}

// Clicking a heat map cell shows that cell's open risks; clicking it again clears it.
export function toggleCell(
  filters: Filters,
  cell: Pick<HeatCell, 'probability' | 'impact'>,
  kind: Kind | null,
): Filters {
  const same = filters.probability === cell.probability && filters.impact === cell.impact
  if (same) return { ...filters, probability: null, impact: null }
  return { ...filters, probability: cell.probability, impact: cell.impact, status: 'open', kind }
}

// The fields an audit row changed, for the history list.
export function changedFields(entry: HistoryEntry): string[] {
  if (!entry.before || !entry.after) return []
  const before = entry.before
  const after = entry.after
  return Object.keys(after).filter(
    (key) => key !== 'version' && JSON.stringify(before[key]) !== JSON.stringify(after[key]),
  )
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    // What is still needed, when the API refuses a step and lists why (submitting a request,
    // passing a gate).
    readonly missing: string[] = [],
  ) {
    super(message)
  }
}

export async function apiError(response: Response): Promise<ApiError> {
  try {
    const body = await response.json()
    const detail = body.detail
    if (typeof detail === 'string') return new ApiError(response.status, detail)
    if (Array.isArray(detail)) {
      const text = detail.map((item: { msg?: string }) => item.msg ?? '').join('; ')
      return new ApiError(response.status, text)
    }
    if (detail && typeof detail.message === 'string') {
      const missing = Array.isArray(detail.missing) ? detail.missing.map(String) : []
      // The proposal checker's open flags (submitting a proposal): each one's section and text.
      if (Array.isArray(detail.flags)) {
        for (const item of detail.flags as { section?: string; text?: string }[]) {
          missing.push(`${item.section}: ${item.text}`)
        }
      }
      // The agent's sections no person has reviewed yet (submitting a proposal).
      if (Array.isArray(detail.sections)) {
        for (const item of detail.sections) missing.push(`${item}: agent draft, not reviewed`)
      }
      // A gate's unmet criteria (passing the approval gate): each one's text and why.
      if (Array.isArray(detail.unmet)) {
        for (const item of detail.unmet as { text?: string; detail?: string | null }[]) {
          missing.push(item.detail ? `${item.text}: ${item.detail}` : String(item.text))
        }
      }
      return new ApiError(response.status, detail.message, missing)
    }
  } catch {
    // Not JSON: fall through to the status text.
  }
  return new ApiError(response.status, `The request failed (${response.status}).`)
}

export async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await apiFetch(path, init)
  if (!response.ok) throw await apiError(response)
  return (await response.json()) as T
}

const base = (projectId: number) => `/api/v1/projects/${projectId}/risks`

export const riskApi = {
  projects: () => call<Page<Project>>('/api/v1/projects?limit=100'),
  people: () => call<Page<Person>>('/api/v1/users?limit=100'),
  library: () => call<Page<RiskTemplate>>('/api/v1/risk-library?limit=100'),
  scales: () => call<RiskScales>('/api/v1/risk-policy/scales'),
  list: (projectId: number, query: string) => call<Page<Risk>>(`${base(projectId)}?${query}`),
  heatmap: (projectId: number, kind: Kind | null) =>
    call<Heatmap>(`${base(projectId)}/heatmap${kind ? `?kind=${kind}` : ''}`),
  get: (projectId: number, riskId: number) => call<Risk>(`${base(projectId)}/${riskId}`),
  history: (projectId: number, riskId: number, offset = 0) =>
    call<Page<HistoryEntry>>(`${base(projectId)}/${riskId}/history?limit=50&offset=${offset}`),
  create: (projectId: number, body: RiskInput) =>
    call<Risk>(base(projectId), { method: 'POST', body: JSON.stringify(body) }),
  fromLibrary: (projectId: number, templateIds: string[]) =>
    call<Risk[]>(`${base(projectId)}/from-library`, {
      method: 'POST',
      body: JSON.stringify({ template_ids: templateIds }),
    }),
  suggest: (projectId: number) =>
    call<RiskSuggestion>(`${base(projectId)}/suggest`, { method: 'POST' }),
  update: (projectId: number, riskId: number, body: Partial<RiskInput> & { version: number }) =>
    call<Risk>(`${base(projectId)}/${riskId}`, { method: 'PATCH', body: JSON.stringify(body) }),
  accept: (
    projectId: number,
    riskId: number,
    body: { version: number; reason: string; review_date: string },
  ) =>
    call<Risk>(`${base(projectId)}/${riskId}/accept`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  open: (projectId: number, riskId: number, version: number) =>
    call<Risk>(`${base(projectId)}/${riskId}/open`, {
      method: 'POST',
      body: JSON.stringify({ version }),
    }),
  reject: (projectId: number, riskId: number, body: { version: number; reason: string }) =>
    call<Risk>(`${base(projectId)}/${riskId}/reject`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  escalations: (offset = 0) =>
    call<Page<EscalatedRisk>>(`/api/v1/risks/escalations?limit=50&offset=${offset}`),
  close: (projectId: number, riskId: number, version: number) =>
    call<Risk>(`${base(projectId)}/${riskId}`, {
      method: 'PATCH',
      body: JSON.stringify({ version, status: 'closed' }),
    }),
}
