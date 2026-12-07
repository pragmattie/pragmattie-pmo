// The agent registry (item 8.3): what agents run here, what each may do alone, who owns it, what
// it has done, and how an admin switches one off. Limits, models and prompts are changed in the
// policy files and settings by a person, never here. The API holds every rule: the switch only
// turns an agent off, and only an admin may use it.

import { ApiError, call } from './risks'

export type StepMode = 'agent' | 'window' | 'person'
export type RunMode = 'off' | 'shadow' | 'enforce'
export type AgentStatus = 'on' | 'off_by_policy' | 'switched_off'

export interface AgentLimit {
  step: string
  mode: StepMode
  effective_mode: StepMode
  window_minutes: number | null
  who: string
}

export interface AgentSwitch {
  on: boolean
  reason: string
  changed_by: string | null
  changed_at: string
}

export interface AgentTotals {
  days: number
  runs: number
  failures: number
  holds: number
  input_tokens: number
  output_tokens: number
  cost_usd: string
}

export interface AgentRun {
  id: number
  when: string
  status: string
  action: string | null
  subject_type: string
  subject_id: string
  input_tokens: number | null
  output_tokens: number | null
  cost_usd: string | null
  // The run's entry in the decision log, when it is a decision there.
  decision_ref: string | null
  project_id: number | null
}

export interface Agent {
  name: string
  purpose: string | null
  owner: string | null
  model: string | null
  status: AgentStatus
  enabled_by_policy: boolean
  switch: AgentSwitch | null
  limits: AgentLimit[]
  history: AgentTotals[]
  recent_runs: AgentRun[]
}

export interface Registry {
  orchestrator_mode: RunMode
  agent_mode: RunMode
  person_steps: string[]
  policy_digest: string
}

export interface AgentList extends Registry {
  agents: Agent[]
}

export interface AgentDetail extends Registry {
  agent: Agent
}

export const REASON_MIN = 10
export const NOT_SET = 'not set'

const base = '/api/v1/agents'

export const agentApi = {
  list: () => call<AgentList>(base),
  get: (name: string) => call<AgentDetail>(`${base}/${encodeURIComponent(name)}`),
  // `expectedMode` is the status the admin saw: if another admin has switched the agent since,
  // the API answers 409 with the current mode and who changed it, and records nothing.
  switch: (name: string, on: boolean, reason: string, expectedMode: AgentStatus) =>
    call<AgentDetail>(`${base}/${encodeURIComponent(name)}/switch`, {
      method: 'POST',
      body: JSON.stringify({ on, reason, expected_mode: expectedMode }),
    }),
}

// A switch the API refused because the agent changed meanwhile (or the policy disables it).
export function isConflict(err: unknown): boolean {
  return err instanceof ApiError && err.status === 409
}

export const STATUS_TEXT: Record<AgentStatus, string> = {
  on: 'On',
  off_by_policy: 'Off by policy',
  switched_off: 'Switched off here',
}

export const STATUS_COLORS: Record<AgentStatus, string> = {
  on: 'success',
  off_by_policy: 'grey',
  switched_off: 'warning',
}

// "intake_agent" -> "Intake agent".
export function words(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1).replace(/_/g, ' ')
}

// A step's mode in plain words: "Agent", "Agent, 15-minute window" or "Person".
export function modeText(limit: Pick<AgentLimit, 'mode' | 'window_minutes'>): string {
  if (limit.mode === 'window') return `Agent, ${limit.window_minutes}-minute window`
  return words(limit.mode)
}

// Why no agent acts whatever its switch says, or null when the agents may act.
export function runWarning(registry: Pick<Registry, 'orchestrator_mode' | 'agent_mode'>): string | null {
  const notes: string[] = []
  if (registry.orchestrator_mode === 'off') {
    notes.push('The orchestrator is off (ORCHESTRATOR_MODE=off): it runs no steps')
  } else if (registry.orchestrator_mode === 'shadow') {
    notes.push('The orchestrator is in shadow (ORCHESTRATOR_MODE=shadow): it records what it would do and changes nothing')
  }
  if (registry.agent_mode !== 'enforce') {
    notes.push(`The agents are off (AGENT_MODE=${registry.agent_mode}): every agent step goes to a person`)
  }
  if (!notes.length) return null
  return `${notes.join('. ')}. No agent acts, whatever its switch says.`
}

// The decision log opened at the run's own decision. No filters, so the decision is always in
// the view of anyone who may read the registry's run history.
export function decisionLink(run: AgentRun): Record<string, string> | null {
  if (!run.decision_ref) return null
  return { ref: run.decision_ref }
}
