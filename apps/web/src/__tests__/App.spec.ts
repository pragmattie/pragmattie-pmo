import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, onMounted, ref } from 'vue'

import App from '../App.vue'
import { brandColors, makeVuetify } from '../plugins/vuetify'
import { setForbiddenHandler, setUnauthorizedHandler } from '../lib/api'
import { checkSession, makeRouter } from '../router'
import { useAuthStore } from '../stores/auth'

global.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
}

async function mountApp() {
  // The router guard uses the auth store, so Pinia must be active before the first navigation.
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = makeRouter(true)
  router.push('/')
  await router.isReady()
  const vuetify = makeVuetify()
  const wrapper = mount({ template: '<v-layout><App /></v-layout>', components: { App } }, {
    global: { plugins: [pinia, router, vuetify] },
  })
  return { wrapper, vuetify }
}

describe('App', () => {
  beforeEach(() => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (path: string) =>
        path === '/api/v1/auth/me'
          ? new Response(JSON.stringify({ detail: 'not signed in' }), { status: 401 })
          : new Response(JSON.stringify({ status: 'ok', version: '0.1.0' })),
      ),
    )
  })
  afterEach(() => vi.unstubAllGlobals())

  it('renders the brand name', async () => {
    const { wrapper } = await mountApp()
    expect(wrapper.get('[data-test="brand"]').text()).toBe('PragMattie PMO')
  })

  it('credits PragMattie Growth Partners, LLC in the footer', async () => {
    const { wrapper } = await mountApp()
    expect(wrapper.get('[data-test="footer"]').text()).toContain('PragMattie Growth Partners, LLC')
  })

  it('uses the pragmattiePmo theme with the brand colours', async () => {
    const { vuetify } = await mountApp()
    expect(brandColors).toEqual({ navy: '#2E3F55', teal: '#1B8A94', gold: '#E8B35A' })
    const theme = vuetify.theme
    expect(theme.global.name.value).toBe('pragmattiePmo')
    const colors = theme.themes.value.pragmattiePmo.colors
    expect(String(colors.primary).toUpperCase()).toBe('#2E3F55')
    expect(String(colors.secondary).toUpperCase()).toBe('#1B8A94')
    expect(String(colors.accent).toUpperCase()).toBe('#E8B35A')
  })
})

describe('the session changing under an open tab (item 11.4)', () => {
  const PM = {
    id: 1,
    email: 'pat.manager@pmo.example',
    display_name: 'Pat Manager',
    role: 'project_manager',
    actions: ['project:read', 'standards:read'],
  }
  const ADMIN = {
    id: 2,
    email: 'max.admin@pmo.example',
    display_name: 'Max Admin',
    role: 'admin',
    actions: ['project:read', 'standards:read'],
  }

  function json(body: unknown, status = 200) {
    return new Response(JSON.stringify(body), {
      status,
      headers: { 'Content-Type': 'application/json' },
    })
  }

  // The cookie the API sees: who `/auth/me` answers with, and who a probe request runs as.
  const session = { user: PM }
  let probeCalls = 0

  // A page that loads a record on mount and shows its own error on a 403.
  const Probe = defineComponent({
    setup() {
      const text = ref('loading')
      onMounted(async () => {
        const { apiFetch } = await import('../lib/api')
        const response = await apiFetch('/api/v1/probe')
        text.value = response.ok ? 'loaded' : 'Your role does not allow this.'
      })
      return () => h('div', { 'data-test': 'probe' }, text.value)
    },
  })

  beforeEach(() => {
    session.user = PM
    probeCalls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (path: string) => {
        if (path === '/api/v1/auth/me') return json(session.user)
        if (path === '/api/v1/probe') {
          probeCalls += 1
          // The page was opened for the PM; the stale request runs as whoever holds the cookie.
          return probeCalls === 1 && session.user.id !== PM.id
            ? json({ detail: 'your role does not allow this' }, 403)
            : json({ ok: true })
        }
        return json({ count: 0 })
      }),
    )
  })
  afterEach(() => {
    setForbiddenHandler(null)
    setUnauthorizedHandler(null)
    vi.unstubAllGlobals()
  })

  async function mountSignedIn() {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = makeRouter(true)
    router.push('/')
    await router.isReady()
    const wrapper = mount({ template: '<v-layout><App /></v-layout>', components: { App } }, {
      global: { plugins: [pinia, router, makeVuetify()] },
    })
    await flushPromises()
    const auth = useAuthStore()
    // Let the next visibility check through the 10-second throttle.
    auth.lastCheckedAt = 0
    return { wrapper, router, auth }
  }

  it('shows the notice and the new name when the tab comes back as another person', async () => {
    const { wrapper, auth } = await mountSignedIn()
    expect(wrapper.get('[data-test="user-name"]').text()).toBe('Pat Manager')
    session.user = ADMIN
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    expect(auth.user?.id).toBe(ADMIN.id)
    expect(wrapper.get('[data-test="user-name"]').text()).toBe('Max Admin')
    expect(wrapper.get('[data-test="session-switched"]').text()).toContain(
      'This browser is now signed in as Max Admin (Admin). ' +
        'Each person needs their own browser profile.',
    )
  })

  it('changes nothing when the same person is still signed in', async () => {
    const { wrapper, auth } = await mountSignedIn()
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    expect(auth.user?.id).toBe(PM.id)
    expect(auth.switches).toBe(0)
    expect(wrapper.get('[data-test="user-name"]').text()).toBe('Pat Manager')
    expect(wrapper.find('[data-test="session-switched"]').exists()).toBe(false)
  })

  it('checks at most once every 10 seconds', async () => {
    const { auth } = await mountSignedIn()
    const fetchMock = vi.mocked(fetch)
    const meCalls = () => fetchMock.mock.calls.filter(([p]) => p === '/api/v1/auth/me').length
    const before = meCalls()
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    document.dispatchEvent(new Event('visibilitychange'))
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    expect(meCalls()).toBe(before + 1)
    expect(auth.switchedTo).toBeNull()
  })

  // Opens /probe signed in as the PM; another sign-in, as `next`, takes the cookie before the
  // page's own request. The page needs `action` when one is given.
  async function openProbeThenSwitchTo(next: typeof PM, action?: string) {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = makeRouter(true)
    router.addRoute({
      path: '/probe',
      name: 'probe',
      component: Probe,
      meta: action ? { action } : {},
    })
    // The guard's first check sees the PM; the switch happens before the page's request.
    const fetchMock = vi.mocked(fetch)
    const original = fetchMock.getMockImplementation()!
    let meSeen = 0
    fetchMock.mockImplementation(async (input, init) => {
      if (input === '/api/v1/auth/me' && meSeen++ === 0) {
        const answer = json(session.user)
        session.user = next
        return answer
      }
      return original(input, init)
    })
    router.push('/probe')
    await router.isReady()
    const wrapper = mount({ template: '<v-layout><App /></v-layout>', components: { App } }, {
      global: { plugins: [pinia, router, makeVuetify()] },
    })
    await flushPromises()
    return { wrapper, router, auth: useAuthStore() }
  }

  it('after a 403 from another person, shows the notice instead of the page error', async () => {
    const { wrapper, router, auth } = await openProbeThenSwitchTo(ADMIN)
    expect(probeCalls).toBe(2)
    expect(auth.user?.id).toBe(ADMIN.id)
    expect(router.currentRoute.value.name).toBe('probe')
    expect(wrapper.get('[data-test="session-switched"]').text()).toContain('Max Admin (Admin)')
    expect(wrapper.get('[data-test="probe"]').text()).toBe('loaded')
    expect(wrapper.text()).not.toContain('Your role does not allow this.')
  })

  it('closing the notice clears it', async () => {
    const { wrapper, auth } = await mountSignedIn()
    session.user = ADMIN
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    await wrapper.get('[data-test="session-switched"] .v-alert__close button').trigger('click')
    expect(auth.switchedTo).toBeNull()
    expect(wrapper.find('[data-test="session-switched"]').exists()).toBe(false)
  })

  it('goes Home when the new person cannot open the page, without loading it as them', async () => {
    const VIEWER = {
      id: 3,
      email: 'vic.viewer@pmo.example',
      display_name: 'Vic Viewer',
      role: 'viewer',
      actions: ['standards:read'],
    }
    const { wrapper, router, auth } = await openProbeThenSwitchTo(VIEWER, 'project:read')
    // Only the stale request ran; the page was never rebuilt and loaded as the viewer.
    expect(probeCalls).toBe(1)
    expect(auth.user?.id).toBe(VIEWER.id)
    expect(router.currentRoute.value.name).toBe('home')
    expect(wrapper.get('[data-test="user-name"]').text()).toBe('Vic Viewer')
    expect(wrapper.get('[data-test="session-switched"]').text()).toContain('Vic Viewer (Viewer)')
    expect(wrapper.find('[data-test="probe"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Your role does not allow this.')
  })

  it('reopens the page once when several checks share one recheck', async () => {
    const { router, auth } = await mountSignedIn()
    const replace = vi.spyOn(router, 'replace')
    session.user = ADMIN
    await Promise.all([checkSession(router, true), checkSession(router, true)])
    expect(replace).toHaveBeenCalledTimes(1)
    expect(auth.switches).toBe(1)
  })
})
