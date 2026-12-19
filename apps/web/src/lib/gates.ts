// Stage gates: the approval gate on a submitted project request (item 4.4), the go-ahead gate on a
// project in planning (item 5.4), the acceptance gate on a project in delivery (item 7.6) and the
// close-out gate on a project in closure (item 7.7). The gate, its criteria and who decides it come
// from the API
// (the gates policy); the web only shows them and hides the decision buttons from roles that
// can't use them. The API checks everything again.

import { type EthicsObjection, type EthicsSeat, MIN_OVERRULE_REASON } from './ethics'
import { call, type Page, type Person } from './risks'

export type GateOutcome = 'pass' | 'return' | 'decline'
// What a gate decides: a project request, a project at the go-ahead gate, a project at the
// acceptance gate, or a project at the close-out gate (item 7.7).
export type GateSubject = 'request' | 'project' | 'acceptance' | 'close_out'

export interface GateCriterion {
  id: string
  text: string
  kind: 'check' | 'person'
  check: string | null
  // An automatic check's result now; a person criterion's tick (null until a decision records one).
  met: boolean | null
  detail: string | null
  note: string | null
}

export interface GateDecision {
  id: number
  gate_id: string
  outcome: GateOutcome
  // null with `decided_by_v1` when v1's governance decided it (an imported project, item 8.5).
  decided_by: number | null
  decided_by_name: string | null
  decided_by_v1?: boolean
  reason: string
  criteria: GateCriterion[]
  policy_version: string
  created_at: string
}

export interface GateInfo {
  id: string
  name: string
  from_stage: string
  to_stage: string
  applies_to: string
  deciders: string[]
}

interface GateBase {
  gate: GateInfo
  criteria: GateCriterion[]
  checks_met: boolean
  // False on an imported project (item 11.2): no criteria are run; the decision is v1's record.
  criteria_checked?: boolean
  policy_version: string
  latest_decision: GateDecision | null
  // The ethics review seat (item 8.4) on a covered gate of high-impact AI work; null elsewhere.
  ethics_review?: EthicsSeat | null
}

// A request at the approval gate.
export interface Gate extends GateBase {
  request_id: number
  request_version: number
  request_status: string
  requested_by: number
  // The project a pass made.
  project_id?: number | null
}

// A frozen copy of a project's plan, made by passing the go-ahead gate. Money is a 2-decimal
// string. It never changes.
export interface BaselinePlan {
  scope_in: string | null
  scope_out: string | null
  milestones: { id: number; name: string; target_date: string; owner_user_id: number | null }[]
  deliverables: { id: number; name: string; milestone_name: string | null }[]
  estimate_lines: { id: number; description: string; category: string; amount: string }[]
  contingency_pct: number
  lines_total: string
  contingency_amount: string
  total: string
}

export interface Baseline {
  id: number
  project_id: number
  number: number
  gate_decision_id: number | null
  change_request_id: number | null
  plan: BaselinePlan
  total: string
  created_at: string
}

// A project at the go-ahead or acceptance gate, with its latest baseline once there is one.
export interface ProjectGate extends GateBase {
  project_id: number
  project_version: number
  project_stage: string
  project_status: string
  pm_user_id: number | null
  baseline: Baseline | null
}

export type AnyGate = Gate | ProjectGate

function isProjectGate(gate: Pick<AnyGate, 'gate'>): gate is ProjectGate {
  return gate.gate.applies_to === 'project'
}

// The subject's version a decision sends back.
export function gateVersion(gate: AnyGate): number {
  return isProjectGate(gate) ? gate.project_version : gate.request_version
}

export interface PersonTick {
  id: string
  met: boolean
  note: string | null
}

export interface GateDecisionInput {
  version: number
  outcome: GateOutcome
  reason: string
  criteria: PersonTick[]
  // Only a pass names the new project's project manager; the API refuses one on the others.
  project_manager_id?: number
  // Only a pass overrules the ethics objections open with the sponsor, a reason each (item 11.6).
  overrules?: { key: string; reason: string }[]
}

// The API's limits (app/models/gate.py).
export const MIN_GATE_REASON = 20
export const MAX_GATE_REASON = 2000
export const MAX_GATE_NOTE = 500

export interface OutcomeChoice {
  value: GateOutcome
  title: string
  color: string
  done: string // the message once it is decided
  explain: string // what the decision does, shown in its dialog
}

const CHOICES: Record<GateSubject, OutcomeChoice[]> = {
  request: [
    {
      value: 'pass',
      title: 'Pass',
      color: 'primary',
      done: 'Request approved at the gate, and its project created.',
      explain:
        'Passing creates the project, its brief, stakeholders and first risks. Name its project manager.',
    },
    {
      value: 'return',
      title: 'Return',
      color: 'secondary',
      done: 'Request returned to draft.',
      explain: 'The request goes back to draft so its project manager can work on it.',
    },
    {
      value: 'decline',
      title: 'Decline',
      color: 'error',
      done: 'Request declined.',
      explain: "A declined request is final: it can't be changed or submitted again.",
    },
  ],
  project: [
    {
      value: 'pass',
      title: 'Pass',
      color: 'primary',
      done: 'Project passed the go-ahead gate: it is in delivery and its plan is the baseline.',
      explain:
        'Passing moves the project to delivery and freezes its plan as the baseline. After that, ' +
        'the plan changes only through change requests.',
    },
    {
      value: 'return',
      title: 'Return',
      color: 'secondary',
      done: 'Project returned: it stays in planning.',
      explain: 'The project stays in planning so its project manager can work on the plan.',
    },
    {
      value: 'decline',
      title: 'Decline',
      color: 'error',
      done: 'Project declined and cancelled.',
      explain:
        "A declined project is cancelled: its plan, proposal and gate can't change after this.",
    },
  ],
  acceptance: [
    {
      value: 'pass',
      title: 'Pass',
      color: 'primary',
      done: 'Project passed the acceptance gate: it is in closure.',
      explain:
        'Passing moves the project to closure: the client has accepted what was agreed in the ' +
        'baseline.',
    },
    {
      value: 'return',
      title: 'Return',
      color: 'secondary',
      done: 'Project returned: it stays in delivery.',
      explain: 'The project stays in delivery so its project manager can finish the work.',
    },
    {
      value: 'decline',
      title: 'Decline',
      color: 'error',
      done: 'Project declined and cancelled.',
      explain: "A declined project is cancelled: it can't be passed to closure after this.",
    },
  ],
  close_out: [
    {
      value: 'pass',
      title: 'Pass',
      color: 'primary',
      done: 'Project passed the close-out gate: it is closed and its closure report is frozen.',
      explain:
        'Passing closes the project and freezes its closure report as it is now: its figures, ' +
        'text, benefits and lessons no longer change.',
    },
    {
      value: 'return',
      title: 'Return',
      color: 'secondary',
      done: 'Project returned: it stays in closure.',
      explain: 'The project stays in closure so its project manager can complete the record.',
    },
    {
      value: 'decline',
      title: 'Decline',
      color: 'error',
      done: 'Project declined and cancelled.',
      explain: "A declined project is cancelled: it can't be closed at the gate after this.",
    },
  ],
}

export function outcomeChoices(subject: GateSubject): OutcomeChoice[] {
  return CHOICES[subject]
}

// The request's choices, as before the go-ahead gate.
export const OUTCOMES = CHOICES.request

const OUTCOME_TEXT: Record<GateSubject, Record<GateOutcome, string>> = {
  request: { pass: 'Passed', return: 'Returned to draft', decline: 'Declined' },
  project: { pass: 'Passed', return: 'Returned', decline: 'Declined' },
  acceptance: { pass: 'Passed', return: 'Returned', decline: 'Declined' },
  close_out: { pass: 'Passed', return: 'Returned', decline: 'Declined' },
}

// The gate's name before it loads.
export const GATE_NAMES: Record<GateSubject, string> = {
  request: 'Approval gate',
  project: 'Go-ahead gate',
  acceptance: 'Acceptance gate',
  close_out: 'Close-out gate',
}

export function outcomeText(outcome: GateOutcome, subject: GateSubject = 'request'): string {
  return OUTCOME_TEXT[subject][outcome] ?? outcome
}

// The decision buttons: a role holding gate:decide that the gate lists, on a subject that can be
// decided now and isn't the person's own: a submitted request they didn't raise, or a project at
// the gate's from stage (planning for the go-ahead gate, delivery for the acceptance gate), not
// cancelled, that they don't manage.
export function canDecideGate(
  gate: AnyGate,
  user: { id: number; role: string } | null,
  holdsDecide: boolean,
): boolean {
  if (!user || !holdsDecide || !gate.gate.deciders.includes(user.role)) return false
  if (isProjectGate(gate)) {
    return (
      gate.project_stage === gate.gate.from_stage &&
      gate.project_status !== 'cancelled' &&
      gate.pm_user_id !== user.id
    )
  }
  return gate.request_status === 'submitted' && gate.requested_by !== user.id
}

// The ethics review criterion (item 8.4), which the API adds on a covered gate.
export const ETHICS_CRITERION = 'ethics_review'

// The ethics objections open with the sponsor (item 11.6): the sponsor overrules them, a reason
// each, as part of Pass. Empty unless the seat is with the sponsor.
export function overrulable(gate: Pick<AnyGate, 'ethics_review'>): EthicsObjection[] {
  const seat = gate.ethics_review
  if (!seat || seat.status !== 'with_sponsor') return []
  const latest = seat.reviews[seat.reviews.length - 1]
  return latest?.objections.filter((o) => o.state === 'open') ?? []
}

// Every objection to overrule has a reason long enough.
export function overrulesReady(
  objections: Pick<EthicsObjection, 'key'>[],
  reasons: Record<string, string>,
): boolean {
  return objections.every((o) => (reasons[o.key] ?? '').trim().length >= MIN_OVERRULE_REASON)
}

// Pass needs every automatic check met and every person criterion ticked with a note. The ethics
// review criterion also counts when the seat is with the sponsor: Pass overrules its objections.
export function readyToPass(
  gate: Pick<AnyGate, 'criteria' | 'ethics_review'>,
  ticks: PersonTick[],
): boolean {
  const overruling = overrulable(gate).length > 0
  return gate.criteria.every((criterion) => {
    if (criterion.kind === 'check') {
      return criterion.met === true || (overruling && criterion.id === ETHICS_CRITERION)
    }
    const tick = ticks.find((t) => t.id === criterion.id)
    return !!tick && tick.met && !!tick.note?.trim()
  })
}

function gateUrl(subject: GateSubject, id: number): string {
  if (subject === 'acceptance') return `/api/v1/projects/${id}/acceptance-gate`
  if (subject === 'close_out') return `/api/v1/projects/${id}/close-out-gate`
  return `/api/v1/${subject === 'project' ? 'projects' : 'requests'}/${id}/gate`
}

export const gateApi = {
  // The people a sponsor may name as the new project's project manager.
  projectManagers: () => call<Page<Person>>('/api/v1/users?role=project_manager&limit=100'),
  get: (subject: GateSubject, id: number) => call<AnyGate>(gateUrl(subject, id)),
  decide: (subject: GateSubject, id: number, body: GateDecisionInput) =>
    call<AnyGate>(gateUrl(subject, id), { method: 'POST', body: JSON.stringify(body) }),
}
