// The ethics reviewer seat (item 8.4): high-impact AI work has an ethics review at the approval
// and go-ahead gates. A real ethics reviewer takes the seat when one exists; otherwise the
// simulated ethics reviewer does, and its review is always labelled "Simulated ethics review".
// Objections go to the project manager, and after the one re-review to the sponsor, who may
// overrule them with Pass at the gate, a written reason against each (item 11.6). The API checks
// every rule again.

import { call } from './risks'

export const SIMULATED_ETHICS_LABEL = 'Simulated ethics review'
export const MIN_OVERRULE_REASON = 20

export type EthicsSubject = 'request' | 'project'

export interface EthicsObjection {
  key: string
  point: string
  change: string
  state: 'open' | 'answered' | 'overruled'
  answer: 'changed' | 'stands' | null
  answer_text: string | null
  overrule_reason: string | null
  // The sponsor who overruled it (item 11.5).
  overrule_actor_name?: string | null
}

export interface EthicsReview {
  id: number
  pass_number: number
  reviewer: 'simulated' | 'person' | 'sponsor'
  simulated: boolean
  label: string
  actor_user_id: number | null
  actor_name: string
  outcome: 'no_objection' | 'objections'
  objections: EthicsObjection[]
  inputs_hash: string
  created_at: string
}

export interface EthicsSeat {
  gate_id: string
  subject_type: EthicsSubject
  subject_id: number
  applies: boolean
  status: 'not_needed' | 'missing' | 'waiting_answers' | 're_review' | 'with_sponsor' | 'clear'
  detail: string
  triggers: string[]
  simulated: boolean
  label: string | null
  reviews: EthicsReview[]
  next_reviewer: 'ethics_reviewer' | 'simulated' | 'sponsor' | null
}

export const STATUS_TEXT: Record<EthicsSeat['status'], string> = {
  not_needed: 'Not needed',
  missing: 'Waiting for the review',
  waiting_answers: "Waiting for the project manager's answers",
  re_review: 'Waiting for the re-review',
  with_sponsor: 'Objections with the sponsor',
  clear: 'Clear',
}

// Who may record the next review: the ethics reviewer, or the sponsor in the reviewer's place
// when the API says so (no ethics reviewer, and the simulated reviewer can't act).
export function mayReview(seat: EthicsSeat, role: string | undefined): boolean {
  if (seat.next_reviewer === null) return false
  if (role === 'ethics_reviewer') return true
  return role === 'sponsor' && seat.next_reviewer === 'sponsor'
}

export function mayAnswer(seat: EthicsSeat, role: string | undefined): boolean {
  return seat.status === 'waiting_answers' && role === 'project_manager'
}

export function mayOverrule(seat: EthicsSeat, role: string | undefined): boolean {
  return seat.status === 'with_sponsor' && role === 'sponsor'
}

// The label a review shows: always "Simulated ethics review" for the simulated reviewer's.
export function reviewLabel(review: Pick<EthicsReview, 'simulated' | 'label'>): string {
  return review.simulated ? SIMULATED_ETHICS_LABEL : review.label
}

const base = (subject: EthicsSubject, id: number) =>
  `/api/v1/${subject === 'request' ? 'requests' : 'projects'}/${id}/ethics-review`

export const ethicsApi = {
  review: (
    subject: EthicsSubject,
    id: number,
    body: { outcome: 'no_objection' | 'objections'; objections: { point: string; change: string }[] },
  ) => call<EthicsSeat>(base(subject, id), { method: 'POST', body: JSON.stringify(body) }),
  answer: (
    subject: EthicsSubject,
    id: number,
    key: string,
    body: { answer: 'changed' | 'stands'; text: string },
  ) =>
    call<EthicsSeat>(`${base(subject, id)}/objections/${key}/answer`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  overrule: (subject: EthicsSubject, id: number, key: string, reason: string) =>
    call<EthicsSeat>(`${base(subject, id)}/objections/${key}/overrule`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),
}

// The high-impact flag (items 8.4, 9.6): high-impact AI work gets an ethics review at its gate.
// Sponsors and project managers hold `high_impact:flag`. While the gate is open, the switch is
// editable only for a person the API would let change it now:
// - setting it: on a request, the one who raised it; on a project, its own sponsor or project
//   manager (anyone holding the permission, when the project names neither);
// - clearing it: a sponsor only; the project's own, or the request's own when it names one who
//   is still an active sponsor (`sponsor_active`), else any sponsor, as the API does.
// Everyone else sees the state read-only. The API checks every rule again, and also refuses to
// clear the flag while a review round is open.
export interface HighImpactRequest {
  status: string
  requested_by: number
  sponsor_user_id?: number | null
  // False once the named sponsor has left or changed role: then any sponsor clears the flag.
  sponsor_active?: boolean
  high_impact?: boolean
}

export interface HighImpactProject {
  stage: string
  origin?: string
  sponsor_user_id: number | null
  pm_user_id: number | null
  high_impact?: boolean
}

export const HIGH_IMPACT_FLAG = 'high_impact:flag'

export function highImpactReason(subject: EthicsSubject): string {
  const gate = subject === 'request' ? 'approval' : 'go-ahead'
  return (
    `High-impact AI work needs an ethics review before it passes the ${gate} gate. ` +
    'Only the sponsor clears the flag.'
  )
}

export function gateOpen(subject: EthicsSubject, row: HighImpactRequest | HighImpactProject) {
  if (subject === 'request') return ['draft', 'submitted'].includes((row as HighImpactRequest).status)
  const project = row as HighImpactProject
  return project.stage === 'planning' && project.origin !== 'imported'
}

export function mayFlag(
  subject: EthicsSubject,
  row: HighImpactRequest | HighImpactProject,
  user: { id: number; role: string; actions?: string[] } | null | undefined,
): boolean {
  if (!user || !user.actions?.includes(HIGH_IMPACT_FLAG) || !gateOpen(subject, row)) return false
  if (row.high_impact) {
    if (user.role !== 'sponsor') return false
    const sponsor = row.sponsor_user_id ?? null
    if (subject === 'project') return sponsor === user.id
    const named = (row as HighImpactRequest).sponsor_active === false ? null : sponsor
    return named === null || named === user.id
  }
  if (subject === 'request') return (row as HighImpactRequest).requested_by === user.id
  const project = row as HighImpactProject
  const named = [project.sponsor_user_id, project.pm_user_id].filter((id) => id !== null)
  return named.length === 0 || named.includes(user.id)
}

export const highImpactApi = {
  set: (subject: EthicsSubject, id: number, highImpact: boolean) =>
    call<{ subject_type: EthicsSubject; subject_id: number; high_impact: boolean }>(
      `/api/v1/${subject === 'request' ? 'requests' : 'projects'}/${id}/high-impact`,
      { method: 'PUT', body: JSON.stringify({ high_impact: highImpact }) },
    ),
}
