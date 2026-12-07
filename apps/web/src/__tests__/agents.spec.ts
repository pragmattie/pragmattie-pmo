import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App.vue'
import {
  type Agent,
  type AgentList,
  type AgentRun,
  decisionLink,
  modeText,
  runWarning,
} from '../lib/agents'
import { makeVuetify } from '../plugins/vuetify'
import { makeRouter } from '../router'

global.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
}

const ACTIONS: Record<string, string[]> = {
  admin: ['agent:switch', 'audit:read', 'orchestrator:run', 'project:read', 'standards:read', 'user:admin'],
  project_manager: ['project:read', 'project:write', 'report:publish', 'risk:accept', 'standards:read'],
  auditor: ['audit:read', 'project:read', 'standards:read'],
  sponsor: ['gate:decide', 'intake:decide', 'project:read', 'proposal:approve', 'risk:accept'],
}

function agent(changes: Partial<Agent> = {}): Agent {
  return {
    name: 'risk_agent',
    purpose: 'Suggests risks for a project and scores them.',
    owner: 'project_manager',
    model: 'claude-sonnet-5-5',
    status: 'on',
    enabled_by_policy: true,
    switch: null,
    limits: [
      { step: 'propose_risks', mode: 'agent', effective_mode: 'agent', window_minutes: null, who: 'project_manager' },
      { step: 'score_risk', mode: 'window', effective_mode: 'window', window_minutes: 15, who: 'project_manager' },
    ],
    history: [
      { days: 7, runs: 2, failures: 1, holds: 1, input_tokens: 150, output_tokens: 20, cost_usd: '0.02' },
      { days: 30, runs: 3, failures: 1, holds: 2, input_tokens: 1150, output_tokens: 320, cost_usd: '0.52' },
    ],
    recent_runs: [
      {
        id: 41,
        when: '2027-01-04T09:01:00',
        status: 'ok',
        action: 'suggest',
        subject_type: 'project',
        subject_id: '2',
        input_tokens: 100,
        output_tokens: 20,
        cost_usd: '0.01',
        decision_ref: 'audit:41',
        project_id: 2,
      },
    ],
    ...changes,
  }
}

function registry(changes: Partial<AgentList> = {}): AgentList {
  return {
    orchestrator_mode: 'enforce',
    agent_mode: 'enforce',
    person_steps: ['approve_proposal', 'pass_gate'],
    policy_digest: 'abc',
    agents: [agent(), agent({ name: 'closure_agent', status: 'off_by_policy', enabled_by_policy: false, purpose: null, owner: null })],
    ...changes,
  }
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const CHANGED =
  'this agent was changed by Other Admin while you were looking: it is now switched off. ' +
  'Nothing was recorded; check it and try again'

function api(role: string, found: AgentList = registry(), conflict = false) {
  const user = { id: 7, email: `${role}@pmo.example`, display_name: 'Test User', role, actions: ACTIONS[role] }
  return vi.fn(async (path: string, init?: RequestInit) => {
    if (path === '/api/v1/auth/me') return json(user)
    if (path === '/api/v1/health') return json({ status: 'ok', version: '0.1.0' })
    if (path === '/api/v1/inbox/count') return json({ count: 0 })
    if (path === '/api/v1/agents') return json(found)
    if (path === '/api/v1/agents/risk_agent' && conflict) {
      const changed = agent({
        status: 'switched_off',
        switch: { on: false, reason: 'Switched off by the other admin', changed_by: 'Other Admin', changed_at: '2027-01-05T10:00:00' },
      })
      return json({ ...found, agent: changed })
    }
    if (path === '/api/v1/agents/risk_agent/switch' && init?.method === 'POST' && conflict) {
      return json({ detail: CHANGED }, 409)
    }
    if (path === '/api/v1/agents/risk_agent/switch' && init?.method === 'POST') {
      const body = JSON.parse(String(init.body))
      const switched = agent({
        status: body.on ? 'on' : 'switched_off',
        switch: { on: body.on, reason: body.reason, changed_by: 'Test User', changed_at: '2027-01-05T10:00:00' },
      })
      return json({ ...found, agent: switched })
    }
    return json({ detail: 'not found' }, 404)
  })
}

async function mountAt(path: string) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = makeRouter(true)
  router.push(path)
  await router.isReady()
  const wrapper = mount({ template: '<v-layout><App /></v-layout>', components: { App } }, {
    global: { plugins: [pinia, router, makeVuetify()] },
    attachTo: document.body,
  })
  await flushPromises()
  return { wrapper, router }
}

describe('agents page', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
  })

  it("shows the orchestrator's mode, and warns when no agent can act", async () => {
    vi.stubGlobal('fetch', api('auditor', registry({ orchestrator_mode: 'shadow' })))
    const { wrapper } = await mountAt('/agents')
    expect(wrapper.get('[data-test="orchestrator-mode"]').text()).toContain('shadow')
    expect(wrapper.get('[data-test="agent-mode"]').text()).toContain('enforce')
    const warning = wrapper.get('[data-test="run-warning"]').text()
    expect(warning).toContain('ORCHESTRATOR_MODE=shadow')
    expect(warning).toContain('No agent acts, whatever its switch says')
  })

  it('has no warning when the orchestrator and agents enforce', async () => {
    vi.stubGlobal('fetch', api('auditor'))
    const { wrapper } = await mountAt('/agents')
    expect(wrapper.find('[data-test="run-warning"]').exists()).toBe(false)
  })

  it("shows an agent's purpose, owner, model, limits and history", async () => {
    vi.stubGlobal('fetch', api('project_manager'))
    const { wrapper } = await mountAt('/agents')
    expect(wrapper.get('[data-test="purpose-risk_agent"]').text()).toContain('Suggests risks')
    expect(wrapper.get('[data-test="owner-risk_agent"]').text()).toBe('Project manager')
    expect(wrapper.get('[data-test="model-risk_agent"]').text()).toBe('claude-sonnet-5-5')
    const score = wrapper.get('[data-test="limit-risk_agent-score_risk"]').text()
    expect(score).toContain('Score risk')
    expect(score).toContain('Agent, 15-minute window')
    expect(score).toContain('Project manager')
    expect(wrapper.get('[data-test="history-risk_agent"]').text()).toContain('0.52')
    expect(wrapper.get('[data-test="run-link-41"]').attributes('href')).toContain('/decisions?')
    expect(wrapper.get('[data-test="person-steps"]').text()).toContain('Pass gate')
  })

  it('says "not set" for a purpose or owner the policy leaves out', async () => {
    vi.stubGlobal('fetch', api('auditor'))
    const { wrapper } = await mountAt('/agents')
    expect(wrapper.get('[data-test="purpose-closure_agent"]').text()).toBe('not set')
    expect(wrapper.get('[data-test="owner-closure_agent"]').text()).toBe('not set')
    expect(wrapper.get('[data-test="status-closure_agent"]').text()).toBe('Off by policy')
  })

  it.each(['auditor', 'project_manager'])('hides the switch from %s', async (role) => {
    vi.stubGlobal('fetch', api(role))
    const { wrapper } = await mountAt('/agents')
    expect(wrapper.find('[data-test="switch-risk_agent"]').exists()).toBe(false)
  })

  it('lets an admin switch an agent off with a reason, but never on against the policy', async () => {
    const fetch = api('admin')
    vi.stubGlobal('fetch', fetch)
    const { wrapper } = await mountAt('/agents')
    // The policy disables the closure agent: no switch is offered.
    expect(wrapper.find('[data-test="switch-closure_agent"]').exists()).toBe(false)
    await wrapper.get('[data-test="switch-risk_agent"]').trigger('click')
    const confirm = () => wrapper.get('[data-test="switch-confirm-risk_agent"]')
    await wrapper.get('[data-test="switch-reason-risk_agent"] textarea').setValue('too short')
    expect(confirm().attributes('disabled')).toBeDefined()
    await wrapper
      .get('[data-test="switch-reason-risk_agent"] textarea')
      .setValue('Paused while its prompt is reviewed')
    await confirm().trigger('click')
    await flushPromises()
    const post = fetch.mock.calls.find(([path]) => path === '/api/v1/agents/risk_agent/switch')
    expect(JSON.parse(String(post![1]!.body))).toEqual({
      on: false,
      reason: 'Paused while its prompt is reviewed',
      expected_mode: 'on',
    })
    expect(wrapper.get('[data-test="status-risk_agent"]').text()).toBe('Switched off here')
    expect(wrapper.get('[data-test="switch-note-risk_agent"]').text()).toContain('Paused while')
    expect(wrapper.get('[data-test="switch-risk_agent"]').text()).toContain('Switch on')
  })

  it("shows a 409's message and refreshes the agent when someone switched it meanwhile", async () => {
    const fetch = api('admin', registry(), true)
    vi.stubGlobal('fetch', fetch)
    const { wrapper } = await mountAt('/agents')
    await wrapper.get('[data-test="switch-risk_agent"]').trigger('click')
    await wrapper
      .get('[data-test="switch-reason-risk_agent"] textarea')
      .setValue('Paused while its prompt is reviewed')
    await wrapper.get('[data-test="switch-confirm-risk_agent"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="switch-form-risk_agent"]').text()).toContain(CHANGED)
    expect(fetch.mock.calls.some(([path]) => path === '/api/v1/agents/risk_agent')).toBe(true)
    expect(wrapper.get('[data-test="status-risk_agent"]').text()).toBe('Switched off here')
    expect(wrapper.get('[data-test="switch-note-risk_agent"]').text()).toContain('Other Admin')
  })

  it('links each run to its decision', async () => {
    vi.stubGlobal('fetch', api('auditor'))
    const { wrapper } = await mountAt('/agents')
    const link = wrapper.get('[data-test="run-link-41"]')
    expect(decodeURIComponent(link.attributes('href')!)).toBe('/decisions?ref=audit:41')
  })

  it('is not in the menu for a sponsor, and its address leads home', async () => {
    vi.stubGlobal('fetch', api('sponsor'))
    const { wrapper, router } = await mountAt('/agents')
    expect(router.currentRoute.value.name).toBe('home')
    expect(wrapper.find('[data-test="nav-agents"]').exists()).toBe(false)
  })
})

describe('agent helpers', () => {
  it('words a mode', () => {
    expect(modeText({ mode: 'agent', window_minutes: null })).toBe('Agent')
    expect(modeText({ mode: 'window', window_minutes: 15 })).toBe('Agent, 15-minute window')
    expect(modeText({ mode: 'person', window_minutes: null })).toBe('Person')
  })

  it('warns when AGENT_MODE is not enforce or the orchestrator is off', () => {
    expect(runWarning({ orchestrator_mode: 'enforce', agent_mode: 'enforce' })).toBeNull()
    expect(runWarning({ orchestrator_mode: 'off', agent_mode: 'enforce' })).toContain('ORCHESTRATOR_MODE=off')
    expect(runWarning({ orchestrator_mode: 'enforce', agent_mode: 'shadow' })).toContain('AGENT_MODE=shadow')
  })

  it('links a run to its exact entry in the decision log', () => {
    const run = agent().recent_runs[0] as AgentRun
    expect(decisionLink(run)).toEqual({ ref: 'audit:41' })
    expect(decisionLink({ ...run, decision_ref: null })).toBeNull()
  })
})
