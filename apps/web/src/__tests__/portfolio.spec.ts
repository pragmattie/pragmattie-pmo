import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App.vue'
import {
  budgetText,
  filtersFromQuery,
  filtersToQuery,
  healthText,
  type PortfolioFilters,
  type PortfolioRow,
  type PortfolioSummary,
  scheduleText,
} from '../lib/portfolio'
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

function row(changes: Partial<PortfolioRow> = {}): PortfolioRow {
  return {
    id: 2,
    name: 'Warehouse forecasting',
    stage: 'delivery',
    status: 'on_track',
    stopped: false,
    client_id: 5,
    client_name: 'Harbour Foods',
    simulated: false,
    imported: false,
    sponsor: 'Dana Sponsor',
    project_manager: 'Pat Lee',
    report_rating: 'amber',
    report_published_at: '2027-03-03T16:00:00',
    report_age_days: 7,
    baseline_number: 1,
    baseline_total: '1000.00',
    spend_to_date: '400.00',
    spent_pct: '40.00',
    late_milestones: 1,
    risks: { High: 1, Medium: 2, Low: 0 },
    escalations: 1,
    next_gate: 'acceptance',
    next_gate_name: 'acceptance gate',
    gate_waiting: [
      { step: 'client_acceptance', holder: 'person', text: 'Waiting on the project manager: deliverable acceptance', count: 1 },
    ],
    flags: [],
    attention: ['health', 'schedule', 'risk'],
    ...changes,
  }
}

const SIMULATED = row({
  id: 3,
  name: 'Store layout',
  simulated: true,
  report_rating: null,
  report_age_days: null,
  attention: [],
})
const IMPORTED = row({
  id: 4,
  name: 'PragMattie Sync',
  stage: 'planning',
  client_id: null,
  client_name: null,
  imported: true,
  baseline_number: null,
  baseline_total: null,
  spend_to_date: null,
  spent_pct: null,
  late_milestones: null,
  next_gate: 'go_ahead',
  next_gate_name: 'go-ahead gate',
  attention: [],
})

function summary(items: PortfolioRow[] = [row(), SIMULATED, IMPORTED]): PortfolioSummary {
  return {
    items,
    total: items.length,
    limit: 100,
    offset: 0,
    totals: {
      by_stage: { planning: 1, delivery: 2, closure: 0, closed: 0 },
      baseline_total: '2000.00',
      spend_to_date: '800.00',
      red: 0,
      amber: 1,
      high_risks: 2,
    },
    sponsors: ['Dana Sponsor'],
    project_managers: ['Pat Lee'],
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
    if (path.startsWith('/api/v1/portfolio/summary')) return json(summary())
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

function summaryCalls(fetch: ReturnType<typeof signedInAs>): URLSearchParams[] {
  return fetch.mock.calls
    .map(([path]) => String(path))
    .filter((p) => p.startsWith('/api/v1/portfolio/summary'))
    .map((p) => new URL(p, 'http://localhost').searchParams)
}

describe('portfolio filters in the address', () => {
  it('round-trip every filter through a query', () => {
    const filters: PortfolioFilters = {
      stage: 'delivery',
      sponsor: 'Dana Sponsor',
      project_manager: 'Pat Lee',
      health: 'amber',
      needs_attention: true,
      show_stopped: true,
    }
    expect(filtersFromQuery(filtersToQuery(filters))).toEqual(filters)
  })

  it('leave out what is not set and ignore what is unknown', () => {
    const none = filtersFromQuery({})
    expect(filtersToQuery(none)).toEqual({})
    expect(filtersFromQuery({ stage: 'intake', health: 'blue', needs_attention: 'yes' })).toEqual(
      none,
    )
  })
})

describe('portfolio words', () => {
  it('says what each figure is, or why there is none', () => {
    expect(healthText(row())).toBe('Amber, 7 days old')
    expect(healthText(SIMULATED)).toBe('No published report')
    expect(budgetText(row())).toBe('400.00 of 1000.00 (40.00%)')
    expect(budgetText(IMPORTED)).toBe('No baseline')
    expect(scheduleText(row())).toBe('1 milestone late or overdue')
    expect(scheduleText(row({ late_milestones: 0 }))).toBe('On track')
    expect(scheduleText(IMPORTED)).toBe('No baseline')
  })
})

describe('the portfolio page', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
  })

  it('is in the menu for a role with project:read', async () => {
    vi.stubGlobal('fetch', signedInAs('sponsor'))
    const { wrapper } = await mountAt('/')
    expect(wrapper.find('[data-test="nav-portfolio"]').exists()).toBe(true)
  })

  it('reads its filters from the address and asks the API for them', async () => {
    const fetch = signedInAs('auditor')
    vi.stubGlobal('fetch', fetch)
    await mountAt('/portfolio?stage=delivery&needs_attention=true&sponsor=Dana+Sponsor')
    const [params] = summaryCalls(fetch)
    expect(params.get('stage')).toBe('delivery')
    expect(params.get('needs_attention')).toBe('true')
    expect(params.get('sponsor')).toBe('Dana Sponsor')
    expect(params.has('health')).toBe(false)
  })

  it('puts a changed filter in the address, and Back from a project keeps it', async () => {
    const fetch = signedInAs('sponsor')
    vi.stubGlobal('fetch', fetch)
    const { wrapper, router } = await mountAt('/portfolio?stage=delivery')
    const toggle = wrapper.findAllComponents({ name: 'VSwitch' }).find((c) =>
      c.attributes('data-test')?.includes('filter-attention'),
    )!
    toggle.vm.$emit('update:modelValue', true)
    await settled()
    expect(router.currentRoute.value.query).toEqual({ stage: 'delivery', needs_attention: 'true' })
    const last = summaryCalls(fetch).at(-1)!
    expect(last.get('needs_attention')).toBe('true')
    expect(last.get('stage')).toBe('delivery')

    await router.push({ name: 'project', params: { id: 2 } })
    await flushPromises()
    router.back()
    await settled()
    expect(router.currentRoute.value.name).toBe('portfolio')
    expect(router.currentRoute.value.query).toEqual({ stage: 'delivery', needs_attention: 'true' })
  })

  it('labels a simulated client and the imported project, grouped by stage', async () => {
    vi.stubGlobal('fetch', signedInAs('auditor'))
    const { wrapper } = await mountAt('/portfolio')
    expect(wrapper.find('[data-test="stage-planning"] [data-test="row-4"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="stage-delivery"] [data-test="row-3"]').exists()).toBe(true)
    const simulated = wrapper.get('[data-test="row-3"]')
    expect(simulated.get('[data-test="row-simulated"]').text()).toBe('Simulated client')
    expect(wrapper.get('[data-test="row-2"]').find('[data-test="row-simulated"]').exists()).toBe(
      false,
    )
    expect(wrapper.get('[data-test="row-4"] [data-test="row-imported"]').text()).toBe('Imported')
  })

  it('shows the totals and each figure linked to its page', async () => {
    vi.stubGlobal('fetch', signedInAs('sponsor'))
    const { wrapper } = await mountAt('/portfolio')
    expect(wrapper.get('[data-test="total-stage-delivery"]').text()).toBe('2')
    expect(wrapper.get('[data-test="total-baseline"]').text()).toBe('2000.00')
    expect(wrapper.get('[data-test="total-high"]').text()).toBe('2')
    const first = wrapper.get('[data-test="row-2"]')
    expect(first.get('[data-test="row-name"]').attributes('href')).toBe('/projects/2')
    expect(first.get('[data-test="row-health"] a').attributes('href')).toBe(
      '/projects/2/status-reports',
    )
    expect(first.get('[data-test="row-budget"] a').attributes('href')).toBe('/projects/2#delivery')
    expect(first.get('[data-test="row-risk"] a').attributes('href')).toBe('/risks?project=2')
    expect(first.get('[data-test="row-escalations"]').text()).toBe(
      '1 escalation to the sponsor',
    )
    expect(first.get('[data-test="row-gate"]').text()).toContain('Acceptance gate')
    expect(first.get('[data-test="row-gate"]').text()).toContain('deliverable acceptance')
    // Read-only: no button on the page changes anything.
    const buttons = wrapper.findAll('main button').map((b) => b.text())
    expect(buttons.every((text) => ['Refresh', 'Back', 'Rules', ''].includes(text.trim()))).toBe(true)
  })
})
