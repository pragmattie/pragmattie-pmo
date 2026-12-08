import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Component } from 'vue'

import App from '../App.vue'
import { byMilestone, featuresOn, ruleText, type Standards } from '../lib/standards'
import { makeVuetify } from '../plugins/vuetify'
import { makeRouter } from '../router'

global.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
}
vi.stubGlobal('visualViewport', new EventTarget())

// --- The real map against the real router (item 10.2). The web app has no YAML parser and this
// run installs nothing, so `readMap` reads the map's structure line by line: the `screens:`
// mapping (route name: title) and each feature's `screens`, written either as a flow list
// (`screens: [a, b]`) or as a block list (one `- a` per line). Any other shape of `screens`
// fails the test rather than being skipped.

const HERE = dirname(fileURLToPath(import.meta.url))
const MAP_TEXT = readFileSync(resolve(HERE, '../../../../docs/standards-map.yaml'), 'utf8')

interface MapShape {
  screens: string[]
  // Feature id to the screens it lists (empty when it lists none).
  features: Map<string, string[]>
}

function readMap(text: string): MapShape {
  const screens: string[] = []
  const features = new Map<string, string[]>()
  let section = ''
  let feature = ''
  let inScreenList = false
  text.split('\n').forEach((line, index) => {
    const where = `standards-map.yaml line ${index + 1}: ${line}`
    if (/^\s*(#.*)?$/.test(line)) return
    const top = /^([a-z_]+):/.exec(line)
    if (top) {
      section = top[1]!
      inScreenList = false
      return
    }
    if (section === 'screens') {
      const entry = /^ {2}([a-z0-9-]+): \S.*$/.exec(line)
      if (!entry) throw new Error(`not a screen: ${where}`)
      screens.push(entry[1]!)
      return
    }
    if (section !== 'features') return
    const id = /^ {2}- id: (\S+)$/.exec(line)
    if (id) {
      feature = id[1]!
      features.set(feature, [])
      inScreenList = false
      return
    }
    if (inScreenList) {
      const item = /^ {6}- ([a-z0-9-]+)$/.exec(line)
      if (item) {
        features.get(feature)!.push(item[1]!)
        return
      }
      inScreenList = false
    }
    if (/^ {4}screens:/.test(line)) {
      if (!feature) throw new Error(`screens outside a feature: ${where}`)
      const flow = /^ {4}screens: \[([a-z0-9, -]*)\]$/.exec(line)
      if (flow) {
        features.set(feature, flow[1]!.split(',').map((s) => s.trim()).filter(Boolean))
      } else if (/^ {4}screens:$/.test(line)) {
        inScreenList = true
      } else {
        throw new Error(`screens is not a list of route names: ${where}`)
      }
    }
  })
  return { screens, features }
}

const MAP = readMap(MAP_TEXT)

// Routed pages: every named route with a page of its own, except the public login page.
function routedPages(): Map<string, Component> {
  const pages = new Map<string, Component>()
  for (const route of makeRouter(true).getRoutes()) {
    const component = route.components?.default
    if (route.name && component && !route.meta.public) pages.set(route.name as string, component)
  }
  return pages
}

function sourceOf(component: Component): string {
  const file = (component as { __file?: string }).__file
  if (!file) throw new Error('component has no source file')
  return readFileSync(file, 'utf8')
}

describe('the standards map and the router', () => {
  it('lists exactly the routed pages as screens', () => {
    expect([...MAP.screens].sort()).toEqual([...routedPages().keys()].sort())
  })

  it('names only real route names in every feature', () => {
    const pages = routedPages()
    const used = MAP.features
    expect(used.size).toBeGreaterThan(60)
    for (const [id, screens] of used) {
      for (const screen of screens) expect(pages.has(screen), `${id}: ${screen}`).toBe(true)
    }
  })

  it('reads a block list of screens as well as a flow list', () => {
    const shape = readMap(
      [
        'version: 1',
        'screens:',
        '  board: Board',
        '  inbox: Inbox',
        'features:',
        '  - id: P6-board',
        '    title: Board',
        '    screens:',
        '      - board',
        '      - inbox',
        '    notes: Cards.',
        '  - id: P6-inbox',
        '    screens: [inbox]',
        '  - id: P1-none',
        '    rules: []',
      ].join('\n'),
    )
    expect(shape.screens).toEqual(['board', 'inbox'])
    expect(Object.fromEntries(shape.features)).toEqual({
      'P6-board': ['board', 'inbox'],
      'P6-inbox': ['inbox'],
      'P1-none': [],
    })
  })

  it('fails on a screens value it cannot read', () => {
    const text = 'features:\n  - id: P6-board\n    screens: board\n'
    expect(() => readMap(text)).toThrow(/not a list of route names/)
  })

  it('puts the Rules control on every routed page that has a feature', () => {
    const pages = routedPages()
    const shown = new Set([...MAP.features.values()].flat())
    for (const screen of ['board', 'inbox', 'projects', 'project', 'risks', 'request', 'standards']) {
      expect(shown.has(screen), screen).toBe(true)
    }
    for (const screen of shown) {
      const source = sourceOf(pages.get(screen)!)
      expect(source, screen).toContain(`<StandardsLens screen="${screen}" />`)
    }
  })
})

// --- The panel and the page, against a small map from a fake API.

const STANDARDS: Standards = {
  version: 1,
  screens: {
    board: 'Board',
    inbox: 'Inbox',
    project: 'Project',
    risks: 'Risk register',
    standards: 'Standards',
  },
  rules: [
    { id: 'R1', title: 'Agent output is a proposal.' },
    { id: 'R5', title: 'Each agent keeps a record.' },
    { id: 'R8', title: null },
  ],
  features: [
    { id: 'P3-risk-register', title: 'Risk register', rules: ['R5', 'R8'], notes: 'Scored by the server.', screens: ['risks'] },
    { id: 'P5-project-plan', title: 'The project plan', rules: ['R1'], notes: 'People write it.', screens: ['project'] },
    { id: 'P6-inbox', title: 'The decision inbox', rules: ['R1'], notes: 'Waiting decisions.', screens: ['inbox'] },
    { id: 'P6-board', title: 'The portfolio board', rules: ['R5'], notes: 'Cards by stage.', screens: ['board'] },
    { id: 'P6-orchestrator', title: 'The orchestrator', rules: ['R1', 'R5'], notes: 'Runs steps.', screens: ['board', 'inbox'] },
    { id: 'P1-seed-portfolio', title: 'Fictional demo clients', rules: [], notes: '', screens: [] },
    { id: 'P10-standards-lens', title: 'Standards lens', rules: ['R5'], notes: 'Read-only.', screens: ['standards'] },
  ],
}

const ALL_ACTIONS = ['audit:read', 'project:read', 'standards:read']

const PROJECT = {
  id: 5,
  client_id: 3,
  client_name: 'Northwind Example Ltd',
  name: 'Warehouse demand forecast',
  stage: 'planning',
  status: 'on_track',
  sponsor: 'Sam Sponsor',
  sponsor_user_id: 2,
  pm: 'Pat Manager',
  pm_user_id: 7,
  request_id: null,
  origin: 'native',
  created_at: '2026-11-03T09:00:00',
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function fakeApi(standards: Standards | null = STANDARDS) {
  const user = { id: 7, email: 'auditor@pmo.example', display_name: 'Ari Auditor', role: 'auditor' }
  return vi.fn(async (input: string) => {
    const path = new URL(input, 'http://localhost').pathname
    if (path === '/api/v1/auth/me') return json({ ...user, actions: ALL_ACTIONS })
    if (path === '/api/v1/standards') {
      return standards ? json(standards) : json({ detail: 'server error' }, 500)
    }
    if (path === '/api/v1/projects/5') return json(PROJECT)
    return json({ detail: `unexpected ${path}` }, 404)
  })
}

async function mountAt(path: string, standards: Standards | null = STANDARDS) {
  const api = fakeApi(standards)
  vi.stubGlobal('fetch', api)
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
  return { wrapper, router, api }
}

function panelFeatures(): string[] {
  return Array.from(document.querySelectorAll('[data-test^="lens-feature-"]')).map((el) =>
    el.getAttribute('data-test')!.replace('lens-feature-', ''),
  )
}

function standardsCalls(api: ReturnType<typeof fakeApi>): number {
  return api.mock.calls.filter(([input]) => String(input).startsWith('/api/v1/standards')).length
}

describe('the Rules panel', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.stubGlobal('visualViewport', new EventTarget())
    document.body.innerHTML = ''
  })

  it.each([
    ['/board', ['P6-board', 'P6-orchestrator']],
    ['/inbox', ['P6-inbox', 'P6-orchestrator']],
    ['/projects/5', ['P5-project-plan']],
    ['/risks', ['P3-risk-register']],
  ])('on %s lists the features shown there', async (path, expected) => {
    const { wrapper, api } = await mountAt(path)
    // Nothing is fetched until the panel is opened.
    expect(standardsCalls(api)).toBe(0)
    await wrapper.get('[data-test="standards-lens"]').trigger('click')
    await flushPromises()
    expect(panelFeatures()).toEqual(expected)
    expect(standardsCalls(api)).toBe(1)
  })

  it('shows each rule with its title, and its id only when it has none', async () => {
    const { wrapper } = await mountAt('/risks')
    await wrapper.get('[data-test="standards-lens"]').trigger('click')
    await flushPromises()
    const feature = document.querySelector('[data-test="lens-feature-P3-risk-register"]')!
    const rules = Array.from(feature.querySelectorAll('li')).map((li) => li.textContent?.trim())
    expect(rules).toEqual(['R5: Each agent keeps a record.', 'R8'])
    expect(feature.textContent).toContain('Scored by the server.')
  })

  it('says when the map could not be loaded', async () => {
    const { wrapper } = await mountAt('/board', null)
    await wrapper.get('[data-test="standards-lens"]').trigger('click')
    await flushPromises()
    expect(document.querySelector('[data-test="standards-error"]')?.textContent).toContain(
      'could not be loaded',
    )
  })
})

describe('the Standards page', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.stubGlobal('visualViewport', new EventTarget())
    document.body.innerHTML = ''
  })

  function listed(wrapper: Awaited<ReturnType<typeof mountAt>>['wrapper']): string[] {
    return wrapper
      .findAll('[data-test^="feature-P"]')
      .map((el) => el.attributes('data-test')!.replace('feature-', ''))
  }

  function milestones(wrapper: Awaited<ReturnType<typeof mountAt>>['wrapper']): string[] {
    return wrapper
      .findAll('[data-test^="milestone-"]')
      .map((el) => el.attributes('data-test')!.replace('milestone-', ''))
  }

  it('lists every feature grouped by milestone', async () => {
    const { wrapper } = await mountAt('/standards')
    expect(milestones(wrapper)).toEqual(['P1', 'P3', 'P5', 'P6', 'P10'])
    expect([...listed(wrapper)].sort()).toEqual(STANDARDS.features.map((f) => f.id).sort())
    const orchestrator = wrapper.get('[data-test="feature-P6-orchestrator"]')
    expect(orchestrator.text()).toContain('R1: Agent output is a proposal.')
    expect(orchestrator.text()).toContain('Runs steps.')
  })

  it('links each feature to the screens it appears on', async () => {
    const { wrapper } = await mountAt('/standards')
    const orchestrator = wrapper.get('[data-test="feature-P6-orchestrator"]')
    expect(orchestrator.get('[data-test="screen-link-board"]').attributes('href')).toBe('/board')
    expect(orchestrator.get('[data-test="screen-link-inbox"]').attributes('href')).toBe('/inbox')
    // A project needs an id: the link goes to the Projects list it is opened from.
    const plan = wrapper.get('[data-test="feature-P5-project-plan"]')
    expect(plan.get('[data-test="screen-link-project"]').attributes('href')).toBe('/projects')
    expect(plan.text()).toContain('Project')
  })

  it('filters by rule, kept in the address', async () => {
    const { wrapper, router } = await mountAt('/standards?rule=R1')
    expect(listed(wrapper)).toEqual(['P5-project-plan', 'P6-inbox', 'P6-orchestrator'])
    await router.push('/standards?rule=R8')
    await flushPromises()
    expect(listed(wrapper)).toEqual(['P3-risk-register'])
    await router.push('/standards')
    await flushPromises()
    expect(listed(wrapper)).toHaveLength(STANDARDS.features.length)
  })

  it('ignores an unknown rule in the address', async () => {
    const { wrapper } = await mountAt('/standards?rule=R99')
    expect(listed(wrapper)).toHaveLength(STANDARDS.features.length)
  })

  it('names no outside standard or body, only our own rule ids', async () => {
    const { wrapper } = await mountAt('/standards')
    const chips = wrapper.findAll('[data-test="feature-rule"]').map((chip) => chip.text())
    expect(chips.every((text) => /^R\d+(: .+)?$/.test(text))).toBe(true)
  })
})

describe('the standards helpers', () => {
  it('finds a screen’s features, groups by milestone and writes rule text', () => {
    expect(featuresOn(STANDARDS, 'inbox').map((f) => f.id)).toEqual(['P6-inbox', 'P6-orchestrator'])
    expect(byMilestone(STANDARDS.features, 'R5').map((g) => g.milestone)).toEqual([
      'P3',
      'P6',
      'P10',
    ])
    expect(ruleText(STANDARDS, 'R1')).toBe('R1: Agent output is a proposal.')
    expect(ruleText(STANDARDS, 'R8')).toBe('R8')
  })
})
