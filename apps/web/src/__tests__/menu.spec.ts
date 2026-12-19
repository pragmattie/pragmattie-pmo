import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Component } from 'vue'

import App from '../App.vue'
import { NAV_ITEMS } from '../lib/nav'
import { makeVuetify } from '../plugins/vuetify'
import { makeRouter } from '../router'

// Every menu item opens its section's front page (item 11.8): from a page deep in the section
// (a filter or an open item in the address, a detail page, or state kept only on the page), the
// click lands on the section's own address and the page is built afresh, so no filter, drawer or
// expanded item stays. Risks and Inbox also follow their address (see their own tests).

global.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
}
vi.stubGlobal('visualViewport', new EventTarget())

const USER = {
  id: 7,
  email: 'admin@pmo.example',
  display_name: 'Test',
  role: 'admin',
  actions: ['project:read', 'project:write', 'audit:read', 'standards:read'],
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

// The pages' own reads answer 404: what a menu click does doesn't depend on them.
function signedIn() {
  return vi.fn(async (path: string) => {
    if (path === '/api/v1/auth/me') return json(USER)
    if (path === '/api/v1/health') return json({ status: 'ok', version: '0.1.0' })
    if (path === '/api/v1/inbox/count') return json({ count: 0 })
    return json({ detail: 'not found' }, 404)
  })
}

// A deep state in each section: the address the person is on before they click the menu.
const DEEP: Record<string, string> = {
  home: '/',
  inbox: '/inbox?open=item-2',
  board: '/board?show_stopped=true&waiting=sponsor',
  portfolio: '/portfolio?stage=planning&needs_attention=true',
  projects: '/projects/5',
  intake: '/intake/1',
  risks: '/risks?project=3&risk=2&from=inbox&item=risk-2',
  decisions: '/decisions?outcome=pass&ref=gate:5',
  agents: '/agents?agent=risk',
  audit: '/audit?page=2',
  standards: '/standards?rule=R1',
}

const ITEMS = [{ name: 'home', path: '/' }, ...NAV_ITEMS]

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

describe('the menu', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.stubGlobal('visualViewport', new EventTarget())
    document.body.innerHTML = ''
  })

  it('has a deep state to test for every menu item', () => {
    expect(Object.keys(DEEP).sort()).toEqual(ITEMS.map((item) => item.name).sort())
  })

  it.each(ITEMS.map((item) => [item.name, item.path]))(
    'opens the %s front page from a deep state, built afresh',
    async (name, path) => {
      vi.stubGlobal('fetch', signedIn())
      const { wrapper, router } = await mountAt(DEEP[name])
      // The page shown before the click: the one the menu item must not leave as it is.
      const view = (): Component => router.currentRoute.value.matched[0].components!.default
      const before = wrapper.findComponent(view()).vm.$.uid
      await wrapper.get(`[data-test="nav-${name}"]`).trigger('click')
      await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe(path))
      await flushPromises()
      expect(router.currentRoute.value.name).toBe(name)
      expect(wrapper.findComponent(view()).vm.$.uid).not.toBe(before)
      wrapper.unmount()
    },
  )

  it('opens the same page afresh when it is already on its front page', async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper, router } = await mountAt('/agents')
    const view = (): Component => router.currentRoute.value.matched[0].components!.default
    const before = wrapper.findComponent(view()).vm.$.uid
    await wrapper.get('[data-test="nav-agents"]').trigger('click')
    await vi.waitFor(() => expect(wrapper.findComponent(view()).vm.$.uid).not.toBe(before))
    expect(router.currentRoute.value.fullPath).toBe('/agents')
    wrapper.unmount()
  })

  it('leaves the page as it is when a guard blocks the click', async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper, router } = await mountAt('/board?show_stopped=true')
    const view = (): Component => router.currentRoute.value.matched[0].components!.default
    const before = wrapper.findComponent(view()).vm.$.uid
    const stop = router.beforeEach(() => false)
    await wrapper.get('[data-test="nav-decisions"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/board?show_stopped=true')
    expect(wrapper.findComponent(view()).vm.$.uid).toBe(before)
    stop()
    wrapper.unmount()
  })

  it('leaves the page already open as it is when a guard blocks the fresh visit', async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper, router } = await mountAt('/agents')
    const view = (): Component => router.currentRoute.value.matched[0].components!.default
    const before = wrapper.findComponent(view()).vm.$.uid
    const stop = router.beforeEach(() => false)
    await wrapper.get('[data-test="nav-agents"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/agents')
    expect(wrapper.findComponent(view()).vm.$.uid).toBe(before)
    stop()
    // The next click with nothing blocking still opens the page afresh.
    await wrapper.get('[data-test="nav-agents"]').trigger('click')
    await vi.waitFor(() => expect(wrapper.findComponent(view()).vm.$.uid).not.toBe(before))
    wrapper.unmount()
  })

  it('rebuilds once for a menu click, not again for a row link or Back after it', async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper, router } = await mountAt('/board?show_stopped=true')
    const view = (): Component => router.currentRoute.value.matched[0].components!.default
    const before = wrapper.findComponent(view()).vm.$.uid
    await wrapper.get('[data-test="nav-board"]').trigger('click')
    await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/board'))
    await flushPromises()
    const fresh = wrapper.findComponent(view()).vm.$.uid
    expect(fresh).not.toBe(before)
    // A link on the page that stays in the section, then Back: the page follows its address.
    await router.push('/board?waiting=sponsor')
    await flushPromises()
    expect(wrapper.findComponent(view()).vm.$.uid).toBe(fresh)
    router.back()
    await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/board'))
    await flushPromises()
    expect(wrapper.findComponent(view()).vm.$.uid).toBe(fresh)
    wrapper.unmount()
  })

  it('does not rebuild for a navigation that overtakes a menu click', async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper, router } = await mountAt('/board?show_stopped=true')
    const view = (): Component => router.currentRoute.value.matched[0].components!.default
    const before = wrapper.findComponent(view()).vm.$.uid
    // The menu's navigation waits on a guard (a slow check) while a row link goes first.
    let release: () => void = () => {}
    const held = new Promise<void>((resolve) => (release = resolve))
    const stop = router.beforeEach(async (to) => {
      if (to.fullPath === '/board') await held
    })
    await wrapper.get('[data-test="nav-board"]').trigger('click')
    await router.push('/board?waiting=sponsor')
    await flushPromises()
    release()
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/board?waiting=sponsor')
    expect(wrapper.findComponent(view()).vm.$.uid).toBe(before)
    stop()
    // Once the click has ended, a later navigation is just a navigation.
    await router.push('/board?show_stopped=true')
    await flushPromises()
    expect(wrapper.findComponent(view()).vm.$.uid).toBe(before)
    wrapper.unmount()
  })

  it('leaves the page as it is for a click that opens a new tab', async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper, router } = await mountAt('/board?show_stopped=true')
    const view = (): Component => router.currentRoute.value.matched[0].components!.default
    const before = wrapper.findComponent(view()).vm.$.uid
    await wrapper.get('[data-test="nav-board"]').trigger('click', { ctrlKey: true })
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/board?show_stopped=true')
    expect(wrapper.findComponent(view()).vm.$.uid).toBe(before)
    wrapper.unmount()
  })
})
