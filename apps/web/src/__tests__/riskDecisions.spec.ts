import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import RiskDrawer from '../components/RiskDrawer.vue'
import { actorText, type HistoryEntry, OPEN_OR_REJECT_HINT, type Risk } from '../lib/risks'
import { makeVuetify } from '../plugins/vuetify'

// Item 11.5: a proposed risk says what Open and Reject mean, and every past decision names the
// person who made it.

const RISK: Risk = {
  id: 6,
  project_id: 3,
  kind: 'threat',
  title: 'Supplier data arrives late',
  cause: 'A cause',
  effect: 'An effect',
  category: 'project',
  objectives: ['schedule'],
  probability: 1,
  impact: 2,
  score: 2,
  band: 'Low',
  response: 'reduce',
  response_plan: 'A plan',
  owner_user_id: null,
  status: 'proposed',
  needs_judgement: false,
  show_in_proposal: false,
  source: 'person',
  escalated_to: null,
  escalated_band: null,
  review_date: null,
  version: 2,
  created_at: '2026-11-01T09:00:00',
  updated_at: '2026-11-01T09:00:00',
}

const OPENED_BY_SECOND_PM: HistoryEntry = {
  id: 41,
  version: 2,
  action: 'open',
  actor_user_id: 22,
  actor_name: 'Riley Second PM',
  actor_role: 'project_manager',
  before: { status: 'proposed' },
  after: { status: 'open' },
  created_at: '2026-11-02T09:00:00',
}

function drawer(risk: Risk, history: HistoryEntry[] = []) {
  return mount(RiskDrawer, {
    props: {
      risk,
      history,
      historyTotal: history.length,
      ownerName: () => '—',
      canWrite: true,
      canAccept: false,
      canClearEscalation: true,
      busy: false,
      message: '',
      messageType: 'success' as const,
    },
    global: { plugins: [makeVuetify()] },
  })
}

describe('the risk drawer (item 11.5)', () => {
  it('shows the open-or-reject hint on a proposed risk', () => {
    const wrapper = drawer(RISK)
    expect(wrapper.get('[data-test="open-or-reject-hint"]').text()).toBe(OPEN_OR_REJECT_HINT)
    expect(wrapper.find('[data-test="open-risk"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="reject-risk"]').exists()).toBe(true)
  })

  it('shows no hint on an open risk', () => {
    const wrapper = drawer({ ...RISK, status: 'open' })
    expect(wrapper.find('[data-test="open-or-reject-hint"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="reject-risk"]').exists()).toBe(false)
  })

  it('names the second project manager, with the role, on a decision they made', () => {
    const wrapper = drawer({ ...RISK, status: 'open' }, [OPENED_BY_SECOND_PM])
    expect(wrapper.get('[data-test="history"]').text()).toContain(
      'Open (version 2) by Riley Second PM (project manager)',
    )
  })

  it('says the system made a change no person made, and copes with no role', () => {
    expect(actorText({ actor_name: null, actor_role: null })).toBe('the system')
    expect(actorText({ actor_name: 'Pat', actor_role: undefined })).toBe('Pat')
  })
})
