import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'

import EthicsReviewSection from '../components/EthicsReviewSection.vue'
import { ethicsSimulated } from '../lib/board'
import {
  type EthicsReview,
  type EthicsSeat,
  mayAnswer,
  mayOverrule,
  mayReview,
  reviewLabel,
  SIMULATED_ETHICS_LABEL,
} from '../lib/ethics'
import { formFor } from '../lib/inbox'
import { makeVuetify } from '../plugins/vuetify'
import { useAuthStore } from '../stores/auth'

// The ethics review seat on a gate (item 8.4).

global.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
}
vi.stubGlobal('visualViewport', new EventTarget())

const ACTIONS: Record<string, string[]> = {
  admin: ['audit:read', 'project:read', 'standards:read', 'user:admin'],
  sponsor: ['gate:decide', 'intake:decide', 'project:read', 'proposal:approve', 'risk:accept'],
  project_manager: ['project:read', 'project:write', 'report:publish', 'risk:accept'],
  ethics_reviewer: ['audit:read', 'gate:decide', 'project:read', 'standards:read'],
  auditor: ['audit:read', 'project:read', 'standards:read'],
}

function review(changes: Partial<EthicsReview> = {}): EthicsReview {
  return {
    id: 1,
    pass_number: 1,
    reviewer: 'simulated',
    simulated: true,
    label: SIMULATED_ETHICS_LABEL,
    actor_user_id: null,
    actor_name: SIMULATED_ETHICS_LABEL,
    outcome: 'objections',
    objections: [
      {
        key: 'o1',
        point: 'The model may treat older claimants differently',
        change: 'Test the model on each age band before go-live',
        state: 'open',
        answer: null,
        answer_text: null,
        overrule_reason: null,
      },
    ],
    inputs_hash: 'b'.repeat(64),
    created_at: '2027-01-04T09:00:00',
    ...changes,
  }
}

function seat(changes: Partial<EthicsSeat> = {}): EthicsSeat {
  return {
    gate_id: 'approval',
    subject_type: 'request',
    subject_id: 6,
    applies: true,
    status: 'waiting_answers',
    detail: 'The project manager answers each objection.',
    triggers: ['a readiness area rated yellow or red'],
    simulated: true,
    label: SIMULATED_ETHICS_LABEL,
    reviews: [review()],
    next_reviewer: null,
    ...changes,
  }
}

function signIn(role: string) {
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuthStore().user = {
    id: 7,
    email: `${role}@pmo.example`,
    display_name: 'Test User',
    role,
    actions: ACTIONS[role],
  }
  return pinia
}

async function mountSeat(role: string, shown: EthicsSeat = seat()) {
  const wrapper = mount(EthicsReviewSection, {
    props: { seat: shown, subject: 'request', subjectId: 6 },
    global: { plugins: [signIn(role), makeVuetify()] },
    attachTo: document.body,
  })
  await flushPromises()
  return wrapper
}

describe('ethics review rules in the web', () => {
  it('labels every simulated review "Simulated ethics review", and a person\'s by its label', () => {
    expect(reviewLabel(review())).toBe('Simulated ethics review')
    expect(reviewLabel({ simulated: true, label: 'anything else' })).toBe('Simulated ethics review')
    expect(reviewLabel({ simulated: false, label: 'Ethics review' })).toBe('Ethics review')
  })

  it('offers each form only to the role that may use it', () => {
    const waiting = seat()
    expect(mayAnswer(waiting, 'project_manager')).toBe(true)
    expect(mayAnswer(waiting, 'sponsor')).toBe(false)
    const withSponsor = seat({ status: 'with_sponsor' })
    expect(mayOverrule(withSponsor, 'sponsor')).toBe(true)
    expect(mayOverrule(withSponsor, 'project_manager')).toBe(false)
    expect(mayOverrule(waiting, 'sponsor')).toBe(false)
    const missing = seat({ status: 'missing', reviews: [], next_reviewer: 'ethics_reviewer' })
    expect(mayReview(missing, 'ethics_reviewer')).toBe(true)
    expect(mayReview(missing, 'sponsor')).toBe(false)
    expect(mayReview({ ...missing, next_reviewer: 'sponsor' }, 'sponsor')).toBe(true)
    expect(mayReview({ ...missing, next_reviewer: null }, 'ethics_reviewer')).toBe(false)
  })

  it('opens the gate from an ethics review inbox item, and spots a simulated step on a card', () => {
    expect(formFor({ step: 'ethics_review', subject_type: 'request' })).toBe('gate')
    const step = { step: 'ethics_review', simulated: true }
    expect(ethicsSimulated({ waiting: [step] } as never)).toBe(true)
    expect(ethicsSimulated({ waiting: [{ ...step, simulated: false }] } as never)).toBe(false)
    expect(ethicsSimulated({ waiting: [{ step: 'client_answer', simulated: true }] } as never)).toBe(
      false,
    )
  })
})

describe('the ethics review section on a gate', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
  })

  it('labels the simulated review on the gate, never as a person', async () => {
    const wrapper = await mountSeat('auditor')
    expect(wrapper.get('[data-test="ethics-simulated"]').text()).toBe('Simulated ethics review')
    const shown = wrapper.get('[data-test="ethics-review-1"]')
    expect(shown.get('[data-test="ethics-review-label"]').text()).toBe('Simulated ethics review')
    expect(wrapper.get('[data-test="ethics-triggers"]').text()).toContain('rated yellow or red')
    expect(wrapper.get('[data-test="objection-o1"]').text()).toContain('Test the model')
    // The auditor sees it but has no form.
    expect(wrapper.find('[data-test="ethics-answer-form"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="ethics-review-form"]').exists()).toBe(false)
  })

  it("shows a real reviewer's review without the simulated label", async () => {
    const person = review({
      reviewer: 'person',
      simulated: false,
      label: 'Ethics review',
      actor_user_id: 12,
      actor_name: 'Sam Reviewer',
      outcome: 'no_objection',
      objections: [],
    })
    const wrapper = await mountSeat(
      'auditor',
      seat({ status: 'clear', simulated: false, label: null, reviews: [person] }),
    )
    expect(wrapper.find('[data-test="ethics-simulated"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="ethics-review-label"]').text()).toBe('Ethics review')
    expect(wrapper.get('[data-test="ethics-review-1"]').text()).toContain('Sam Reviewer')
  })

  it('names the sponsor who overruled an objection (item 11.5)', async () => {
    const overruled = review({
      id: 2,
      pass_number: 2,
      objections: [
        {
          ...review().objections[0],
          state: 'overruled',
          overrule_reason: 'The age bands were tested in the pilot already',
          overrule_actor_name: 'Jordan Sponsor',
        },
      ],
    })
    const wrapper = await mountSeat('auditor', seat({ status: 'clear', reviews: [overruled] }))
    expect(wrapper.get('[data-test="overrule-line"]').text()).toBe(
      'Overruled by Jordan Sponsor (sponsor): The age bands were tested in the pilot already',
    )
  })

  it('shows an answer already given with the new wording, from the stored values', async () => {
    const given = { ...review().objections[0], state: 'answered' as const }
    const answered = review({
      objections: [
        { ...given, answer: 'changed', answer_text: 'Added a test for each age band' },
        { ...given, key: 'o2', answer: 'stands', answer_text: 'Already in the contract' },
      ],
    })
    const wrapper = await mountSeat('auditor', seat({ status: 're_review', reviews: [answered] }))
    const lines = wrapper.findAll('[data-test="answer-line"]').map((l) => l.text())
    expect(lines).toEqual([
      'Answer (I changed the work): Added a test for each age band',
      "Answer (No change: here's why): Already in the contract",
    ])
    expect(wrapper.text()).not.toContain('change made')
  })

  it('explains to the project manager what each objection needs, with the new labels', async () => {
    const wrapper = await mountSeat('project_manager')
    expect(wrapper.get('[data-test="ethics-answer-explain"]').text()).toBe(
      'The ethics reviewer raised these points. For each one, either change the work and say what ' +
        'you changed, or explain why it should stand as it is. The reviewer then looks once more; ' +
        'anything still open goes to the sponsor.',
    )
    const form = wrapper.get('[data-test="ethics-answer-form"]')
    expect(form.get('[data-test="ethics-answer-choice"]').text()).toContain('I changed the work')
    expect(form.get('[data-test="ethics-answer-text"]').text()).toContain('What I changed')
    wrapper.findComponent({ name: 'VSelect' }).vm.$emit('update:modelValue', 'stands')
    await flushPromises()
    expect(form.get('[data-test="ethics-answer-choice"]').text()).toContain("No change: here's why")
    expect(form.get('[data-test="ethics-answer-text"]').text()).toContain('Why it stands')
    expect(wrapper.find('[data-test="ethics-use-pass"]').exists()).toBe(false)
  })

  it('sends the stored answer values, unchanged', async () => {
    const sent: { path: string; body: unknown }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string, init: RequestInit = {}) => {
        const path = new URL(input, 'http://localhost').pathname
        sent.push({ path, body: JSON.parse(String(init.body)) })
        return new Response(JSON.stringify(seat({ status: 're_review' })), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }),
    )
    const wrapper = await mountSeat('project_manager')
    wrapper.findComponent({ name: 'VSelect' }).vm.$emit('update:modelValue', 'stands')
    const text = 'The notice is in the contract already'
    await wrapper.get('[data-test="ethics-answer-text"] input').setValue(text)
    await wrapper.get('[data-test="ethics-answer"]').trigger('click')
    await flushPromises()
    expect(sent).toEqual([
      {
        path: '/api/v1/requests/6/ethics-review/objections/o1/answer',
        body: { answer: 'stands', text },
      },
    ])
  })

  it('tells the sponsor to use Pass, with no overrule form of its own (item 11.6)', async () => {
    const answered = review({
      objections: [{ ...review().objections[0], state: 'answered', answer: 'stands' }],
    })
    const again = review({ id: 2, pass_number: 2 })
    const wrapper = await mountSeat(
      'sponsor',
      seat({ status: 'with_sponsor', reviews: [answered, again] }),
    )
    expect(wrapper.get('[data-test="ethics-use-pass"]').text()).toContain('use Pass below')
    expect(wrapper.find('[data-test="ethics-overrule-form"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="ethics-overrule"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="ethics-answer-explain"]').exists()).toBe(false)
  })
})
