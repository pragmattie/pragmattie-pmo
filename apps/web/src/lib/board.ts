// The portfolio board (item 6.4): every request and project as a card in a column by stage, with
// what each is waiting on. The API computes it all fresh on each read, from the tables and the
// orchestrator's next steps; the page only shows it, polls it and links to each card's page.

import type { LocationQuery, RouteLocationRaw } from 'vue-router'

import { label } from './projects'
import type { ProposalStatus } from './proposals'
import { call } from './risks'

export interface Waiting {
  step: string
  subject_type: string
  subject_id: number
  // `agent`: an agent has it (now, or after a window a person may hold). `person`: a person.
  holder: 'agent' | 'person'
  who: string
  text: string
  due_at: string | null
  simulated: boolean
  // A grouped line (item 7.9): how many steps it stands for and the subject ids it covers, in
  // order ("Waiting on the project manager: 5 risks to score").
  count: number
  subject_ids: number[]
  // The column the card moves to once this step is done, and its title; such lines come first.
  next_column: string | null
  next_column_title: string | null
}

export interface Card {
  key: string
  kind: 'request' | 'project'
  id: number
  column: string
  name: string
  client_id: number | null
  client_name: string | null
  project_manager: string | null
  health: string | null
  proposal_status: string | null
  top_risk_band: string | null
  open_risks: number
  plan_total: string | null
  top_budget: string | null
  stopped: boolean
  held_by: 'agent' | 'person' | null
  // The simulated client takes one of the card's steps, or the card's client is simulated.
  simulated: boolean
  client_simulated: boolean
  // The latest published status report (item 7.5): its overall rating, when it was published and
  // how many days ago.
  report_rating: 'green' | 'amber' | 'red' | null
  report_published_at: string | null
  report_age_days: number | null
  waiting: Waiting[]
}

export interface Column {
  id: string
  title: string
  cards: Card[]
}

export interface Summary {
  counts: Record<string, number>
  planning_value: string
  delivery_value: string
  open_medium_high_risks: number
  decisions_waiting: number
  stopped: number
}

export interface Board {
  columns: Column[]
  summary: Summary
  clients: { id: number; name: string }[]
  project_managers: string[]
}

export interface BoardFilters {
  client_id: number | null
  project_manager: string | null
  waiting: 'person' | 'agent' | null
  show_stopped: boolean
}

export const POLL_MS = 15_000
// How long a card that moved stays highlighted.
export const HIGHLIGHT_MS = 4_000
export const NOTHING_WAITING = 'Nothing waiting'

export const WAITING_CHOICES = [
  { title: 'Anyone', value: null },
  { title: 'Waiting on a person', value: 'person' },
  { title: 'Waiting on an agent', value: 'agent' },
]

export function boardQuery(filters: BoardFilters): string {
  const params = new URLSearchParams()
  if (filters.client_id !== null) params.set('client_id', String(filters.client_id))
  if (filters.project_manager) params.set('project_manager', filters.project_manager)
  if (filters.waiting) params.set('waiting', filters.waiting)
  if (filters.show_stopped) params.set('show_stopped', 'true')
  const query = params.toString()
  return query ? `?${query}` : ''
}

export const NO_FILTERS: BoardFilters = {
  client_id: null,
  project_manager: null,
  waiting: null,
  show_stopped: false,
}

// One query value as a string, or null when it is missing, repeated or empty.
function one(value: LocationQuery[string] | undefined): string | null {
  return typeof value === 'string' && value !== '' ? value : null
}

// The board's filters from the page's query string (item 9.4), so a refresh, Back or a shared
// link shows the same board. A value that isn't valid is ignored, never an error.
export function filtersFromQuery(query: LocationQuery): BoardFilters {
  const client = one(query.client_id)
  const waiting = one(query.waiting)
  return {
    client_id: client !== null && /^[1-9]\d{0,9}$/.test(client) ? Number(client) : null,
    project_manager: one(query.project_manager),
    waiting: waiting === 'person' || waiting === 'agent' ? waiting : null,
    show_stopped: one(query.show_stopped) === 'true',
  }
}

// The page's query string for the filters: the same keys the API takes, only those set.
export function filtersToQuery(filters: BoardFilters): Record<string, string> {
  return Object.fromEntries(new URLSearchParams(boardQuery(filters)))
}

export function sameFilters(a: BoardFilters, b: BoardFilters): boolean {
  return (
    a.client_id === b.client_id &&
    a.project_manager === b.project_manager &&
    a.waiting === b.waiting &&
    a.show_stopped === b.show_stopped
  )
}

// The filters without a client or project manager the board doesn't offer (from a link that is
// out of date or was typed by hand), so they are ignored rather than showing an empty board.
export function knownFilters(filters: BoardFilters, board: Board): BoardFilters {
  const client = board.clients.some((c) => c.id === filters.client_id) ? filters.client_id : null
  const manager =
    filters.project_manager !== null && board.project_managers.includes(filters.project_manager)
      ? filters.project_manager
      : null
  return { ...filters, client_id: client, project_manager: manager }
}

// The health chip's colour, from the project's status.
const HEALTH_COLORS: Record<string, string> = {
  on_track: 'success',
  at_risk: 'warning',
  off_track: 'error',
  on_hold: 'grey',
  complete: 'info',
  cancelled: 'grey',
}

export function healthColor(status: string): string {
  return HEALTH_COLORS[status] ?? 'grey'
}

export function healthText(status: string): string {
  return label(status)
}

// "Plan 110.00 of 150.50", or what is missing.
export function moneyText(card: Pick<Card, 'kind' | 'plan_total' | 'top_budget'>): string {
  const top = card.top_budget ? `top budget ${card.top_budget}` : 'no top budget'
  if (card.kind === 'request') return card.top_budget ? `Top budget ${card.top_budget}` : 'No top budget'
  if (card.plan_total === null) return `No plan yet; ${top}`
  return `Plan ${card.plan_total} of ${top}`
}

// The proposal chip, in words (item 7.9): one for every proposal status.
export const PROPOSAL_CHIP: Record<ProposalStatus, string> = {
  draft: 'Proposal: draft',
  submitted: 'Proposal: waiting for the sponsor',
  approved: 'Proposal: approved',
  sent: 'Proposal: sent to the client',
  accepted: 'Proposal: accepted by the client',
  declined: 'Proposal: declined by the client',
  withdrawn: 'Proposal: withdrawn',
}

export function proposalText(status: string): string {
  return PROPOSAL_CHIP[status as ProposalStatus] ?? `Proposal: ${label(status).toLowerCase()}`
}

// "Updated 14:05": when the board was last read successfully, in the person's own time.
export function updatedText(at: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `Updated ${pad(at.getHours())}:${pad(at.getMinutes())}`
}

export function risksText(card: Pick<Card, 'open_risks' | 'top_risk_band'>): string {
  if (!card.open_risks) return 'No open risks'
  const noun = card.open_risks === 1 ? 'open risk' : 'open risks'
  return card.top_risk_band
    ? `${card.open_risks} ${noun}, highest ${card.top_risk_band}`
    : `${card.open_risks} ${noun}`
}

// "Last report: Amber, 7 days old", for a project with a published status report (item 7.5).
const RATING_WORDS = { green: 'Green', amber: 'Amber', red: 'Red' } as const

export function reportText(
  card: Pick<Card, 'report_rating' | 'report_age_days'>,
): string | null {
  if (card.report_rating === null || card.report_age_days === null) return null
  const days = card.report_age_days
  const age = days === 0 ? 'published today' : `${days} day${days === 1 ? '' : 's'} old`
  return `Last report: ${RATING_WORDS[card.report_rating]}, ${age}`
}

export const RATING_COLORS = { green: 'success', amber: 'warning', red: 'error' } as const

// Where a card leads: the request's page, or the project's.
export function cardLink(card: Pick<Card, 'kind' | 'id'>) {
  return { name: card.kind === 'request' ? 'request' : 'project', params: { id: card.id } }
}

// Where one waiting line leads (item 9.4): the page that already shows the item it is about. A
// risk opens on the register with its drawer open (or, for a grouped line, on the project's
// register); a status report on the project's Status reports page at that report, or its one-page
// view when the sponsor hasn't opened it; a report or closure report still to draft on its page.
// A deliverable, proposal or change request opens on its project's page, which shows each one.
export function lineLink(card: Pick<Card, 'kind' | 'id'>, line: Waiting): RouteLocationRaw {
  if (card.kind === 'request') return cardLink(card)
  const project = String(card.id)
  const id = String(line.subject_id)
  switch (line.subject_type) {
    case 'risk':
      return line.count > 1
        ? { name: 'risks', query: { project } }
        : { name: 'risks', query: { project, risk: id } }
    case 'status_report':
      if (line.step === 'report_unread' && line.count === 1) {
        return { name: 'status-report-executive', params: { id: project, reportId: id } }
      }
      return line.count > 1
        ? { name: 'status-reports', params: { id: project } }
        : { name: 'status-reports', params: { id: project }, query: { report: id } }
    case 'project':
      if (line.step === 'draft_status_report') {
        return { name: 'status-reports', params: { id: project } }
      }
      if (line.step === 'draft_closure_report') {
        return { name: 'closure-report', params: { id: project } }
      }
      return cardLink(card)
    default:
      return cardLink(card)
  }
}

// What a card's column and waiting state are, to tell when one has moved between reads.
export function cardState(card: Card): string {
  return [card.column, card.held_by ?? '', ...card.waiting.map((w) => `${w.holder}:${w.text}`)].join(
    '|',
  )
}

// The cards that were on the last board and have changed column or waiting state since.
export function movedKeys(before: Map<string, string>, board: Board): string[] {
  const moved = []
  for (const column of board.columns) {
    for (const card of column.cards) {
      const was = before.get(card.key)
      if (was !== undefined && was !== cardState(card)) moved.push(card.key)
    }
  }
  return moved
}

export function states(board: Board): Map<string, string> {
  return new Map(board.columns.flatMap((c) => c.cards.map((card) => [card.key, cardState(card)])))
}

export const boardApi = {
  get: (filters: BoardFilters) => call<Board>(`/api/v1/board${boardQuery(filters)}`),
}

// A card whose ethics review step the simulated ethics reviewer takes, or whose open objections it
// raised (item 8.4): labelled "Simulated ethics review", never "Simulated client".
export function ethicsSimulated(card: Pick<Card, 'waiting'>): boolean {
  return card.waiting.some((w) => w.step === 'ethics_review' && w.simulated)
}
