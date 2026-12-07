import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'

import HighImpactSwitch from '../components/HighImpactSwitch.vue'
import RequestForm from '../components/RequestForm.vue'
import {
  type EthicsSubject,
  type HighImpactProject,
  type HighImpactRequest,
  highImpactReason,
  mayFlag,
} from '../lib/ethics'
import type { ProjectRequest } from '../lib/intake'
import { makeVuetify } from '../plugins/vuetify'
import { useAuthStore } from '../stores/auth'

// The high-impact flag's switch and the request's sponsor (item 9.6).

global.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
}
vi.stubGlobal('visualViewport', new EventTarget())

const ACTIONS: Record<string, string[]> = {
  sponsor: ['gate:decide', 'high_impact:flag', 'intake:decide', 'project:read'],
  project_manager: ['high_impact:flag', 'project:read', 'project:write', 'risk:accept'],
  ethics_reviewer: ['audit:read', 'gate:decide', 'project:read', 'standards:read'],
  auditor: ['audit:read', 'project:read', 'standards:read'],
}

const ME = 7

function user(role: string, id = ME) {
  return { id, role, actions: ACTIONS[role] }
}

function requestRow(changes: Partial<HighImpactRequest> = {}): HighImpactRequest {
  return { status: 'submitted', requested_by: ME, sponsor_user_id: null, high_impact: false, ...changes }
}

function projectRow(changes: Partial<HighImpactProject> = {}): HighImpactProject {
  return {
    stage: 'planning',
    origin: 'native',
    sponsor_user_id: 2,
    pm_user_id: ME,
    high_impact: false,
    ...changes,
  }
}

function signIn(role: string, id = ME) {
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuthStore().user = {
    id,
    email: `${role}@pmo.example`,
    display_name: 'Test User',
    role,
    actions: ACTIONS[role],
  }
  return pinia
}

async function mountSwitch(
  role: string,
  subject: EthicsSubject,
  row: HighImpactRequest | HighImpactProject,
  id = ME,
) {
  const wrapper = mount(HighImpactSwitch, {
    props: { subject, subjectId: 5, row },
    global: { plugins: [signIn(role, id), makeVuetify()] },
    attachTo: document.body,
  })
  await flushPromises()
  return wrapper
}

function answer(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('who may change the high-impact flag', () => {
  it('lets only the one who raised a request set its flag, while its gate is open', () => {
    expect(mayFlag('request', requestRow(), user('project_manager'))).toBe(true)
    expect(mayFlag('request', requestRow({ requested_by: 99 }), user('project_manager'))).toBe(
      false,
    )
    expect(mayFlag('request', requestRow({ status: 'draft' }), user('project_manager'))).toBe(true)
    for (const status of ['approved', 'declined', 'withdrawn']) {
      expect(mayFlag('request', requestRow({ status }), user('project_manager'))).toBe(false)
    }
  })

  it('never lets the auditor or the ethics reviewer change it', () => {
    for (const role of ['auditor', 'ethics_reviewer']) {
      expect(mayFlag('request', requestRow(), user(role))).toBe(false)
      expect(mayFlag('project', projectRow({ pm_user_id: null, sponsor_user_id: null }), user(role)))
        .toBe(false)
    }
    expect(mayFlag('request', requestRow(), null)).toBe(false)
  })

  it("lets only a request's named sponsor clear its flag, or any sponsor when none is named", () => {
    const flagged = requestRow({ high_impact: true, requested_by: 99 })
    expect(mayFlag('request', flagged, user('sponsor'))).toBe(true)
    expect(mayFlag('request', { ...flagged, sponsor_user_id: ME }, user('sponsor'))).toBe(true)
    expect(mayFlag('request', { ...flagged, sponsor_user_id: 3 }, user('sponsor'))).toBe(false)
    expect(mayFlag('request', { ...flagged, requested_by: ME }, user('project_manager'))).toBe(
      false,
    )
  })

  it('lets any sponsor clear the flag once the named sponsor is no longer an active sponsor', () => {
    const flagged = requestRow({ high_impact: true, requested_by: 99, sponsor_user_id: 3 })
    expect(mayFlag('request', { ...flagged, sponsor_active: true }, user('sponsor'))).toBe(false)
    expect(mayFlag('request', { ...flagged, sponsor_active: false }, user('sponsor'))).toBe(true)
    expect(
      mayFlag('request', { ...flagged, sponsor_active: false }, user('project_manager')),
    ).toBe(false)
  })

  it("lets a project's own sponsor or project manager set it, and only its sponsor clear it", () => {
    expect(mayFlag('project', projectRow(), user('project_manager'))).toBe(true)
    expect(mayFlag('project', projectRow({ pm_user_id: 8 }), user('project_manager'))).toBe(false)
    const flagged = projectRow({ high_impact: true, sponsor_user_id: ME, pm_user_id: 8 })
    expect(mayFlag('project', flagged, user('sponsor'))).toBe(true)
    expect(mayFlag('project', { ...flagged, sponsor_user_id: 3 }, user('sponsor'))).toBe(false)
    expect(mayFlag('project', projectRow({ stage: 'delivery' }), user('project_manager'))).toBe(
      false,
    )
    expect(mayFlag('project', projectRow({ origin: 'imported' }), user('project_manager'))).toBe(
      false,
    )
  })

  it('says why the flag matters at each gate', () => {
    expect(highImpactReason('request')).toContain('ethics review before it passes the approval gate')
    expect(highImpactReason('project')).toContain('go-ahead gate')
  })
})

describe('the High impact switch', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.stubGlobal('visualViewport', new EventTarget())
    document.body.innerHTML = ''
  })

  it('shows the switch and the reason to a person allowed to change it', async () => {
    const wrapper = await mountSwitch('project_manager', 'request', requestRow())
    expect(wrapper.find('[data-test="high-impact-switch"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="high-impact-state"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="high-impact-reason"]').text()).toContain('ethics review')
  })

  it('shows the state read-only to everyone else, and once the gate is decided', async () => {
    for (const role of ['auditor', 'ethics_reviewer']) {
      const wrapper = await mountSwitch(role, 'request', requestRow({ high_impact: true }))
      expect(wrapper.find('[data-test="high-impact-switch"]').exists()).toBe(false)
      expect(wrapper.get('[data-test="high-impact-state"]').text()).toBe('High impact: Yes')
      expect(wrapper.get('[data-test="high-impact-reason"]').text()).toContain('approval gate')
      wrapper.unmount()
    }
    const decided = await mountSwitch('project_manager', 'request', requestRow({ status: 'approved' }))
    expect(decided.find('[data-test="high-impact-switch"]').exists()).toBe(false)
    expect(decided.get('[data-test="high-impact-state"]').text()).toBe('High impact: No')
  })

  it('sends the change and tells the page', async () => {
    const sent: { path: string; method: string; body: unknown }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string, init: RequestInit = {}) => {
        const path = new URL(input, 'http://localhost').pathname
        sent.push({ path, method: String(init.method), body: JSON.parse(String(init.body)) })
        return answer({ subject_type: 'project', subject_id: 5, high_impact: true })
      }),
    )
    const wrapper = await mountSwitch('project_manager', 'project', projectRow())
    await wrapper.get('[data-test="high-impact-switch"] input').setValue(true)
    await flushPromises()
    expect(sent).toEqual([
      { path: '/api/v1/projects/5/high-impact', method: 'PUT', body: { high_impact: true } },
    ])
    expect(wrapper.emitted('changed')).toEqual([[true]])
    expect(wrapper.find('[data-test="high-impact-error"]').exists()).toBe(false)
  })

  it("shows the API's message when the change is refused", async () => {
    const detail =
      "the high-impact flag can't be cleared while an ethics review round is open: waiting"
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => answer({ detail }, 409)),
    )
    const flagged = requestRow({ high_impact: true, requested_by: 99 })
    const wrapper = await mountSwitch('sponsor', 'request', flagged)
    await wrapper.get('[data-test="high-impact-switch"] input').setValue(false)
    await flushPromises()
    expect(wrapper.get('[data-test="high-impact-error"]').text()).toBe(detail)
    expect(wrapper.emitted('changed')).toBeUndefined()
  })
})

describe("the request form's sponsor", () => {
  afterEach(() => {
    document.body.innerHTML = ''
  })

  it("shows and sends the request's sponsor", async () => {
    const vuetify = makeVuetify()
    const named = {
      id: 1,
      title: 'Forecast pilot',
      client_id: null,
      client_name: null,
      asked_for: 'A forecast',
      problem: 'Stock-outs',
      outcome: 'Fewer stock-outs',
      budget_low: null,
      budget_high: null,
      wanted_by: null,
      uses_ai: true,
      known_risks: null,
      sponsor_user_id: 2,
      sponsor_name: 'Sam Sponsor',
      requested_by: ME,
      requested_by_name: 'Pat Manager',
      status: 'draft',
      submitted_at: null,
      version: 1,
      created_at: '2026-12-01T09:00:00',
      updated_at: '2026-12-01T09:00:00',
    } as ProjectRequest
    const sponsors = [{ id: 2, display_name: 'Sam Sponsor' }]
    const wrapper = mount(RequestForm, {
      props: { modelValue: true, request: named, clients: [], sponsors, busy: false, error: '' },
      global: { plugins: [vuetify] },
      attachTo: document.body,
    })
    await flushPromises()
    expect(document.body.querySelector('[data-test="field-sponsor"]')?.textContent).toContain(
      'Sam Sponsor',
    )
    ;(document.body.querySelector('[data-test="form-save"]') as HTMLElement).click()
    await flushPromises()
    const [[saved]] = wrapper.emitted('save') as [[Record<string, unknown>]]
    expect(saved.sponsor_user_id).toBe(2)
    wrapper.unmount()
  })

  it('names a sponsor who is no longer active and keeps them on save', async () => {
    const vuetify = makeVuetify()
    const named = {
      id: 1,
      title: 'Forecast pilot',
      client_id: null,
      client_name: null,
      asked_for: 'A forecast',
      problem: 'Stock-outs',
      outcome: 'Fewer stock-outs',
      budget_low: null,
      budget_high: null,
      wanted_by: null,
      uses_ai: true,
      known_risks: null,
      sponsor_user_id: 3,
      sponsor_name: 'Gale Former',
      sponsor_active: false,
      requested_by: ME,
      requested_by_name: 'Pat Manager',
      status: 'draft',
      submitted_at: null,
      version: 1,
      created_at: '2026-12-01T09:00:00',
      updated_at: '2026-12-01T09:00:00',
    } as ProjectRequest
    const sponsors = [{ id: 2, display_name: 'Sam Sponsor' }]
    const wrapper = mount(RequestForm, {
      props: { modelValue: true, request: named, clients: [], sponsors, busy: false, error: '' },
      global: { plugins: [vuetify] },
      attachTo: document.body,
    })
    await flushPromises()
    expect(document.body.querySelector('[data-test="field-sponsor"]')?.textContent).toContain(
      'Gale Former (inactive)',
    )
    ;(document.body.querySelector('[data-test="form-save"]') as HTMLElement).click()
    await flushPromises()
    const [[saved]] = wrapper.emitted('save') as [[Record<string, unknown>]]
    expect(saved.sponsor_user_id).toBe(3)
    wrapper.unmount()
  })
})
