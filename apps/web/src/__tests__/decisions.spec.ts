import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App.vue'
import {
  actorText,
  csvPath,
  type Decision,
  type DecisionFilters,
  type DecisionPage,
  filtersFromQuery,
  filtersToQuery,
  NO_FILTERS,
  recordFields,
  subjectLink,
} from '../lib/decisions'
import { makeVuetify } from '../plugins/vuetify'
import { makeRouter } from '../router'

global.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
}

const ACTIONS: Record<string, string[]> = {
  sponsor: ['gate:decide', 'intake:decide', 'project:read', 'proposal:approve', 'risk:accept'],
  auditor: ['audit:read', 'project:read', 'standards:read'],
}

function decision(changes: Partial<Decision> = {}): Decision {
  return {
    when: '2027-01-04T09:01:00',
    kind: 'risk_acceptance',
    kind_title: 'Risk acceptance',
    summary: 'Accepted the risk',
    subject_type: 'risk',
    subject_id: '41',
    subject_title: 'Risk 41',
    project_id: 2,
    project_name: 'Warehouse forecasting',
    request_id: null,
    actor: 'Dana Sponsor',
    actor_kind: 'person',
    actor_role: 'sponsor',
    outcome: 'accepted',
    reason: 'Within appetite',
    source_ref: 'audit:1',
    record: {
      inputs: null,
      output: { status: 'accepted' },
      changes: { status: { from: 'open', to: 'accepted' } },
      model: null,
      prompt_version: null,
      input_tokens: null,
      output_tokens: null,
      cost_usd: null,
    },
    ...changes,
  }
}

const SIMULATED = decision({
  kind: 'deliverable_acceptance',
  kind_title: 'Deliverable acceptance',
  summary: 'Accepted the deliverable',
  subject_type: 'plan_deliverable',
  subject_id: '21',
  subject_title: 'Deliverable 21',
  actor: 'Simulated client',
  actor_kind: 'simulated',
  actor_role: null,
  reason: null,
  source_ref: 'audit:2',
})

const V1 = decision({
  kind: 'gate_decision',
  kind_title: 'Gate decision',
  summary: 'Passed the go-ahead gate',
  subject_type: 'project',
  subject_id: '2',
  subject_title: 'Project 2',
  actor: 'v1 governance',
  actor_kind: 'v1',
  actor_role: null,
  source_ref: 'audit:3',
})

const AGENT = decision({
  kind: 'agent_draft',
  kind_title: 'Agent draft or suggestion',
  summary: 'Drafted for a person to review',
  subject_type: 'project',
  subject_id: '2',
  subject_title: 'Project 2',
  actor: 'Planner agent',
  actor_kind: 'agent',
  actor_role: null,
  outcome: 'proposed',
  reason: null,
  source_ref: 'audit:4',
  record: {
    inputs: { project: 'inputs' },
    output: { plan: 'draft' },
    changes: null,
    model: 'claude-test',
    prompt_version: 'v1',
    input_tokens: 120,
    output_tokens: 80,
    cost_usd: '0.01',
  },
})

// Item 8.4: the simulated ethics reviewer's review, never shown as a person's.
const ETHICS = decision({
  kind: 'ethics_review',
  kind_title: 'Ethics review',
  summary: 'Simulated ethics review at the approval gate: objections raised',
  subject_type: 'request',
  subject_id: '6',
  subject_title: 'Request 6',
  project_id: null,
  project_name: null,
  request_id: 6,
  actor: 'Simulated ethics review',
  actor_kind: 'simulated',
  actor_role: null,
  outcome: 'reviewed',
  reason: null,
  source_ref: 'audit:5',
})

function page(): DecisionPage {
  return {
    items: [decision(), SIMULATED, V1, AGENT, ETHICS],
    total: 5,
    limit: 50,
    offset: 0,
    kinds: [{ id: 'risk_acceptance', title: 'Risk acceptance' }],
    outcomes: [{ id: 'accepted', title: 'Accepted' }],
    projects: [{ id: 2, name: 'Warehouse forecasting' }],
    ref: null,
    ref_found: false,
  }
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function signedInAs(role: string) {
  const user = { id: 7, email: `${role}@pmo.example`, display_name: 'Test', role, actions: ACTIONS[role] }
  return vi.fn(async (path: string) => {
    if (path === '/api/v1/auth/me') return json(user)
    if (path === '/api/v1/health') return json({ status: 'ok', version: '0.1.0' })
    if (path === '/api/v1/inbox/count') return json({ count: 0 })
    if (path.startsWith('/api/v1/decisions?')) {
      // The API finds a ref only among the page's decisions here.
      const ref = new URL(path, 'http://localhost').searchParams.get('ref')
      const found = page()
      if (ref && found.items.some((d) => d.source_ref === ref)) {
        return json({ ...found, ref, ref_found: true })
      }
      return json(found)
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

// A navigation finishes after its guards, which wait on more than one promise turn.
async function settled() {
  await flushPromises()
  await new Promise((resolve) => setTimeout(resolve, 10))
  await flushPromises()
}

function listCalls(fetch: ReturnType<typeof signedInAs>): URLSearchParams[] {
  return fetch.mock.calls
    .map(([path]) => String(path))
    .filter((p) => p.startsWith('/api/v1/decisions?'))
    .map((p) => new URL(p, 'http://localhost').searchParams)
}

describe('decision log filters in the address', () => {
  it('round-trip every filter through a query', () => {
    const filters: DecisionFilters = {
      project: 2,
      kind: 'risk_acceptance',
      who: 'simulated',
      outcome: 'not_accepted',
      date_from: '2027-01-01',
      date_to: '2027-01-31',
    }
    expect(filtersFromQuery(filtersToQuery(filters))).toEqual(filters)
    for (const who of ['person', 'agent', 'simulated', 'v1'] as const) {
      expect(filtersFromQuery(filtersToQuery({ ...NO_FILTERS, who }))).toEqual({ ...NO_FILTERS, who })
    }
  })

  it('leave out what is not set and ignore what is unknown', () => {
    expect(filtersToQuery(NO_FILTERS)).toEqual({})
    expect(filtersFromQuery({})).toEqual(NO_FILTERS)
    expect(
      filtersFromQuery({ project: 'abc', who: 'robot', kind: 'DROP TABLE', date_from: '4 Jan' }),
    ).toEqual(NO_FILTERS)
  })

  it('export the same filter as the page', () => {
    expect(csvPath(NO_FILTERS)).toBe('/api/v1/decisions.csv')
    expect(csvPath({ ...NO_FILTERS, project: 2, who: 'v1' })).toBe(
      '/api/v1/decisions.csv?project=2&who=v1',
    )
  })
})

describe('decision log words', () => {
  it('labels simulated and v1 actors so neither is taken for a person', () => {
    expect(actorText(decision())).toBe('Dana Sponsor (sponsor)')
    expect(actorText(SIMULATED)).toBe('Simulated client (simulated)')
    expect(actorText(V1)).toBe('v1 governance')
    expect(actorText(AGENT)).toBe('Planner agent (agent)')
    expect(actorText(ETHICS)).toBe('Simulated ethics review (simulated)')
  })

  it('names the person behind a risk decision with their role (item 11.5)', () => {
    const second = decision({ actor: 'Riley Second PM', actor_role: 'project_manager' })
    expect(actorText(second)).toBe('Riley Second PM (project manager)')
    expect(Object.fromEntries(recordFields(second)).Who).toBe('Riley Second PM (project manager)')
    // A person whose role isn't on record is still named.
    expect(actorText(decision({ actor_role: null }))).toBe('Dana Sponsor')
  })

  it("opens an agent's entry to its inputs, output, model, tokens and cost", () => {
    const fields = Object.fromEntries(recordFields(AGENT))
    expect(fields['Model']).toBe('claude-test')
    expect(fields['Input tokens']).toBe('120')
    expect(fields['Output tokens']).toBe('80')
    expect(fields['Cost (USD)']).toBe('0.01')
    expect(fields['Inputs']).toContain('inputs')
    expect(fields['Output']).toContain('draft')
  })

  it("opens a person's entry to their reason and what changed", () => {
    const fields = Object.fromEntries(recordFields(decision()))
    expect(fields['Reason']).toBe('Within appetite')
    expect(fields['What changed']).toContain('accepted')
    expect(fields['Model']).toBeUndefined()
  })

  it('links each subject to its page', () => {
    expect(subjectLink(decision())).toEqual({
      name: 'risks',
      query: { project: '2', risk: '41' },
    })
    expect(subjectLink(V1)).toEqual({ name: 'project', params: { id: 2 } })
    expect(
      subjectLink(decision({ subject_type: 'request', subject_id: '7', project_id: null })),
    ).toEqual({ name: 'request', params: { id: '7' } })
  })
})

describe('the decision log page', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
  })

  it('is in the menu for a sponsor and an auditor', async () => {
    for (const role of ['sponsor', 'auditor']) {
      vi.stubGlobal('fetch', signedInAs(role))
      const { wrapper } = await mountAt('/')
      expect(wrapper.find('[data-test="nav-decisions"]').exists()).toBe(true)
      wrapper.unmount()
    }
  })

  it('reads its filters from the address and asks the API for them', async () => {
    const fetch = signedInAs('auditor')
    vi.stubGlobal('fetch', fetch)
    await mountAt('/decisions?project=2&who=simulated&date_from=2027-01-01')
    await settled()
    const [params] = listCalls(fetch)
    expect(params.get('project')).toBe('2')
    expect(params.get('who')).toBe('simulated')
    expect(params.get('date_from')).toBe('2027-01-01')
    expect(params.has('kind')).toBe(false)
  })

  it('puts a changed filter in the address', async () => {
    const fetch = signedInAs('sponsor')
    vi.stubGlobal('fetch', fetch)
    const { wrapper, router } = await mountAt('/decisions?project=2')
    const who = wrapper
      .findAllComponents({ name: 'VSelect' })
      .find((c) => c.attributes('data-test') === 'filter-who')!
    who.vm.$emit('update:modelValue', 'v1')
    await settled()
    expect(router.currentRoute.value.query).toEqual({ project: '2', who: 'v1' })
    expect(listCalls(fetch).at(-1)?.get('who')).toBe('v1')
  })

  it('labels the simulated client and v1 governance in the list', async () => {
    vi.stubGlobal('fetch', signedInAs('auditor'))
    const { wrapper } = await mountAt('/decisions')
    await settled()
    expect(wrapper.find('[data-test="actor-audit:1"]').text()).toBe('Dana Sponsor (sponsor)')
    expect(wrapper.find('[data-test="actor-audit:2"]').text()).toBe('Simulated client (simulated)')
    expect(wrapper.find('[data-test="actor-audit:3"]').text()).toBe('v1 governance')
    expect(wrapper.find('[data-test="actor-audit:4"]').text()).toBe('Planner agent (agent)')
    expect(wrapper.find('[data-test="actor-audit:5"]').text()).toBe(
      'Simulated ethics review (simulated)',
    )
  })

  it('opens the decision a link asks for', async () => {
    const fetch = signedInAs('auditor')
    vi.stubGlobal('fetch', fetch)
    const { wrapper } = await mountAt('/decisions?ref=audit:4')
    await settled()
    expect(listCalls(fetch)[0].get('ref')).toBe('audit:4')
    expect(document.querySelector('[data-test="decision-detail"]')?.textContent).toContain(
      AGENT.summary,
    )
    expect(wrapper.find('[data-test="decisions-not-in-view"]').exists()).toBe(false)
  })

  it("says a decision that isn't found isn't in your view, and shows the log", async () => {
    vi.stubGlobal('fetch', signedInAs('sponsor'))
    const { wrapper } = await mountAt('/decisions?ref=audit:999')
    await settled()
    expect(wrapper.get('[data-test="decisions-not-in-view"]').text()).toContain(
      "That decision isn't in your view",
    )
    expect(document.querySelector('[data-test="decision-detail"]')).toBeNull()
    expect(wrapper.find('[data-test="actor-audit:1"]').exists()).toBe(true)
  })
})
