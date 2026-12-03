// The portfolio dashboard (item 8.1): every project past intake, one row each, with its health,
// budget, schedule, risk, next gate and report flags, plus totals. The API computes it all fresh on
// each read from the functions the project pages, the board and the inbox use; the page only shows
// it and links to where each figure comes from. It decides and changes nothing.

import type { LocationQuery, LocationQueryRaw } from 'vue-router'

import { call } from './risks'

export type Stage = 'planning' | 'delivery' | 'closure' | 'closed'
export type Rating = 'green' | 'amber' | 'red'
export type HealthChoice = Rating | 'none'

export interface Line {
  step: string
  holder: 'agent' | 'person'
  text: string
  count: number
}

export interface PortfolioRow {
  id: number
  name: string
  stage: Stage
  status: string
  stopped: boolean
  client_id: number | null
  client_name: string | null
  simulated: boolean
  imported: boolean
  sponsor: string
  project_manager: string
  report_rating: Rating | null
  report_published_at: string | null
  report_age_days: number | null
  baseline_number: number | null
  baseline_total: string | null
  spend_to_date: string | null
  spent_pct: string | null
  late_milestones: number | null
  // Open risks by band, highest first.
  risks: Record<string, number>
  escalations: number
  next_gate: string | null
  next_gate_name: string | null
  gate_waiting: Line[]
  flags: Line[]
  // Why the row needs attention: `health`, `schedule`, `risk`, `flags`.
  attention: string[]
}

export interface PortfolioTotals {
  by_stage: Record<string, number>
  baseline_total: string
  spend_to_date: string
  red: number
  amber: number
  high_risks: number
}

export interface PortfolioSummary {
  items: PortfolioRow[]
  total: number
  limit: number
  offset: number
  totals: PortfolioTotals
  sponsors: string[]
  project_managers: string[]
}

export interface PortfolioFilters {
  stage: Stage | null
  sponsor: string | null
  project_manager: string | null
  health: HealthChoice | null
  needs_attention: boolean
  show_stopped: boolean
}

export const STAGES: { id: Stage; title: string }[] = [
  { id: 'planning', title: 'Planning' },
  { id: 'delivery', title: 'Delivery' },
  { id: 'closure', title: 'Closure' },
  { id: 'closed', title: 'Closed' },
]

export const HEALTH_CHOICES: { title: string; value: HealthChoice | null }[] = [
  { title: 'Any health', value: null },
  { title: 'Red', value: 'red' },
  { title: 'Amber', value: 'amber' },
  { title: 'Green', value: 'green' },
  { title: 'No published report', value: 'none' },
]

export const PAGE_SIZE = 100

const STAGE_IDS = STAGES.map((s) => s.id) as string[]
const HEALTH_IDS = ['green', 'amber', 'red', 'none']

function one(value: LocationQuery[string]): string | null {
  const first = Array.isArray(value) ? value[0] : value
  return typeof first === 'string' && first !== '' ? first : null
}

// The filters a page address holds, so Back and a bookmark keep them. Anything unknown is ignored.
export function filtersFromQuery(query: LocationQuery): PortfolioFilters {
  const stage = one(query.stage)
  const health = one(query.health)
  return {
    stage: stage && STAGE_IDS.includes(stage) ? (stage as Stage) : null,
    sponsor: one(query.sponsor),
    project_manager: one(query.project_manager),
    health: health && HEALTH_IDS.includes(health) ? (health as HealthChoice) : null,
    needs_attention: one(query.needs_attention) === 'true',
    show_stopped: one(query.show_stopped) === 'true',
  }
}

// The filters as a page address's query (and the API's): only those that are set.
export function filtersToQuery(filters: PortfolioFilters): Record<string, string> {
  const query: Record<string, string> = {}
  if (filters.stage) query.stage = filters.stage
  if (filters.sponsor) query.sponsor = filters.sponsor
  if (filters.project_manager) query.project_manager = filters.project_manager
  if (filters.health) query.health = filters.health
  if (filters.needs_attention) query.needs_attention = 'true'
  if (filters.show_stopped) query.show_stopped = 'true'
  return query
}

export function sameQuery(a: LocationQueryRaw, b: LocationQueryRaw): boolean {
  return JSON.stringify(Object.entries(a).sort()) === JSON.stringify(Object.entries(b).sort())
}

const RATING_WORDS: Record<Rating, string> = { green: 'Green', amber: 'Amber', red: 'Red' }
export const RATING_COLORS = { green: 'success', amber: 'warning', red: 'error' } as const

// "Amber, 7 days old", or "No published report".
export function healthText(row: Pick<PortfolioRow, 'report_rating' | 'report_age_days'>): string {
  if (row.report_rating === null) return 'No published report'
  const days = row.report_age_days ?? 0
  const age = days === 0 ? 'published today' : `${days} day${days === 1 ? '' : 's'} old`
  return `${RATING_WORDS[row.report_rating]}, ${age}`
}

// "400.00 of 1000.00 (40.00%)", or "No baseline" before the go-ahead gate.
export function budgetText(
  row: Pick<PortfolioRow, 'baseline_total' | 'spend_to_date' | 'spent_pct'>,
): string {
  if (row.baseline_total === null) return 'No baseline'
  if (row.spend_to_date === null) return `No spend yet of ${row.baseline_total}`
  const pct = row.spent_pct === null ? '' : ` (${row.spent_pct}%)`
  return `${row.spend_to_date} of ${row.baseline_total}${pct}`
}

// "On track", "2 milestones late", or "No baseline".
export function scheduleText(row: Pick<PortfolioRow, 'late_milestones'>): string {
  if (row.late_milestones === null) return 'No baseline'
  if (row.late_milestones === 0) return 'On track'
  const n = row.late_milestones
  return `${n} milestone${n === 1 ? '' : 's'} late or overdue`
}

export function escalationText(n: number): string {
  if (!n) return ''
  return `${n} escalation${n === 1 ? '' : 's'} to the sponsor`
}

export function gateText(row: Pick<PortfolioRow, 'next_gate_name'>): string {
  if (!row.next_gate_name) return 'No gate left'
  const name = row.next_gate_name
  return name.charAt(0).toUpperCase() + name.slice(1)
}

export const ATTENTION_WORDS: Record<string, string> = {
  health: 'Health',
  schedule: 'Schedule',
  risk: 'Risk',
  flags: 'Report flags',
}

// The rows of one stage, in the API's order.
export function rowsIn(summary: PortfolioSummary, stage: Stage): PortfolioRow[] {
  return summary.items.filter((row) => row.stage === stage)
}

// Where each figure comes from (R1: the page links to where a person acts).
export const links = {
  project: (row: Pick<PortfolioRow, 'id'>) => ({ name: 'project', params: { id: row.id } }),
  reports: (row: Pick<PortfolioRow, 'id'>) => ({ name: 'status-reports', params: { id: row.id } }),
  delivery: (row: Pick<PortfolioRow, 'id'>) => ({
    name: 'project',
    params: { id: row.id },
    hash: '#delivery',
  }),
  risks: (row: Pick<PortfolioRow, 'id'>) => ({ name: 'risks', query: { project: String(row.id) } }),
  board: () => ({ name: 'board' }),
}

export const portfolioApi = {
  summary: (filters: PortfolioFilters) => {
    const params = new URLSearchParams({ ...filtersToQuery(filters), limit: String(PAGE_SIZE) })
    return call<PortfolioSummary>(`/api/v1/portfolio/summary?${params.toString()}`)
  },
}
