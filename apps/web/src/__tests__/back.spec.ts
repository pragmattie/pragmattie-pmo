import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App.vue'
import { makeVuetify } from '../plugins/vuetify'
import { makeRouter } from '../router'
import { useAuthStore } from '../stores/auth'

global.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
}

// Back on every page but Home (item 7.9). The pages' own reads answer 404 here: Back doesn't
// depend on them.
function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const USER = {
  id: 7,
  email: 'sponsor@pmo.example',
  display_name: 'Test',
  role: 'sponsor',
  actions: ['project:read', 'standards:read', 'gate:decide', 'proposal:approve', 'risk:accept'],
}

const PROJECT = {
  id: 6,
  client_id: null,
  client_name: null,
  name: 'Warehouse demand forecast',
  stage: 'planning',
  status: 'on_track',
  sponsor: 'Sam Sponsor',
  sponsor_user_id: 2,
  pm: 'Pat Manager',
  pm_user_id: 3,
  request_id: null,
  high_impact: false,
  created_at: '2026-11-03T09:00:00',
}

function signedIn() {
  return vi.fn(async (path: string) => {
    if (path === '/api/v1/auth/me') return json(USER)
    if (path === '/api/v1/health') return json({ status: 'ok', version: '0.1.0' })
    if (path === '/api/v1/inbox/count') return json({ count: 0 })
    // Project 6, so its page shows its Back (a page that failed to load shows only the error).
    if (path === '/api/v1/projects/6') return json(PROJECT)
    if (path === '/api/v1/projects/6/stakeholders' || path === '/api/v1/projects/6/assumptions') {
      return json({ items: [], total: 0, limit: 100, offset: 0 })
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

async function go(router: ReturnType<typeof makeRouter>, path: string) {
  await router.push(path)
  await flushPromises()
}

describe('Back', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
  })

  it('returns to the page the person came from, with its query', async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper, router } = await mountAt('/inbox?open=risk-3')
    await go(router, '/board')
    const back = wrapper.find('[data-test="back"]')
    expect(back.text()).toBe('Back')
    await back.trigger('click')
    await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/inbox?open=risk-3'))
    wrapper.unmount()
  })

  it("keeps the page's latest query, and a change to it is not a page to go back to", async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper, router } = await mountAt('/board')
    await go(router, '/intake/1')
    await go(router, '/projects/5/status-reports')
    await go(router, '/projects/5/status-reports?report=2')
    await wrapper.find('[data-test="back"]').trigger('click')
    await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/intake/1'))
    // And on back to the page before that.
    await wrapper.find('[data-test="back"]').trigger('click')
    await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/board'))
    // Opened directly and gone back to, the board has no earlier page and no parent.
    expect(wrapper.find('[data-test="back"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('adds a step when the page before is reached by a link or the menu', async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper, router } = await mountAt('/board')
    await go(router, '/projects/5')
    // Board again by the menu: a new step, so Back leads to Project 5, not off the trail.
    await go(router, '/board')
    const back = wrapper.find('[data-test="back"]')
    expect(back.text()).toBe('Back')
    await back.trigger('click')
    await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/projects/5'))
    wrapper.unmount()
  })

  it("shortens the trail on the browser's Back", async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper, router } = await mountAt('/board')
    await go(router, '/projects/5')
    router.back()
    await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/board'))
    await flushPromises()
    // Back on the board it was opened on: no earlier page and no parent.
    expect(wrapper.find('[data-test="back"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('goes to the breadcrumb parent and says so when there is no earlier page', async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper, router } = await mountAt('/projects/5/status-reports')
    const back = wrapper.find('[data-test="back"]')
    expect(back.text()).toBe('Back to Project')
    await back.trigger('click')
    await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/projects/5'))
    wrapper.unmount()
  })

  it('leads from the executive report back to its status report (item 9.4)', async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper, router } = await mountAt('/projects/5/status-reports/31/executive')
    const back = wrapper.find('[data-test="back"]')
    expect(back.text()).toBe('Back to Status report')
    await back.trigger('click')
    await vi.waitFor(() =>
      expect(router.currentRoute.value.fullPath).toBe('/projects/5/status-reports?report=31'),
    )
    wrapper.unmount()
  })

  it('is not shown on a page with neither an earlier page nor a parent', async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper } = await mountAt('/board')
    expect(wrapper.find('[data-test="page-title"], h1').exists()).toBe(true)
    expect(wrapper.find('[data-test="back"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('is not on Home', async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper, router } = await mountAt('/board')
    await go(router, '/')
    expect(wrapper.find('[data-test="back"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="back-to-inbox"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows only Back to Inbox on a page opened from the Inbox', async () => {
    vi.stubGlobal('fetch', signedIn())
    const { wrapper, router } = await mountAt('/inbox')
    await go(router, '/intake/1?from=inbox&item=request-1')
    expect(wrapper.find('[data-test="back"]').exists()).toBe(false)
    const toInbox = wrapper.find('[data-test="back-to-inbox"]')
    expect(toInbox.text()).toBe('Back to Inbox')
    expect(toInbox.attributes('href')).toBe('/inbox?open=request-1')
    wrapper.unmount()
  })

  it('starts again after signing in, so it never leads to the sign-in page', async () => {
    let signedInYet = false
    const fetch = signedIn()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (path: string) =>
        path === '/api/v1/auth/me' && !signedInYet ? json({ detail: 'no session' }, 401) : fetch(path),
      ),
    )
    const { wrapper, router } = await mountAt('/intake/1')
    expect(router.currentRoute.value.name).toBe('login')
    signedInYet = true
    await useAuthStore().fetchMe()
    await go(router, '/intake/1')
    expect(wrapper.find('[data-test="back"]').text()).toBe('Back to Intake')
    wrapper.unmount()
  })

  // The demo's paths, walked one person per browser profile (item 11.8).
  describe("the demo's paths", () => {
    async function back(wrapper: Awaited<ReturnType<typeof mountAt>>['wrapper']) {
      await wrapper.get('[data-test="back"]').trigger('click')
      await flushPromises()
    }

    it('Inbox, a project, its Risks, the drawer open, then Back and Back to Inbox', async () => {
      vi.stubGlobal('fetch', signedIn())
      const { wrapper, router } = await mountAt('/board')
      await go(router, '/inbox')
      await go(router, '/projects/6?from=inbox&item=item-2')
      await go(router, '/risks?project=5')
      // The drawer open in the address: the same page, so not a step of its own.
      await router.replace('/risks?project=5&risk=9')
      await flushPromises()
      await back(wrapper)
      await vi.waitFor(() =>
        expect(router.currentRoute.value.fullPath).toBe('/projects/6?from=inbox&item=item-2'),
      )
      await flushPromises()
      await wrapper.get('[data-test="back-to-inbox"]').trigger('click')
      await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/inbox?open=item-2'))
      await flushPromises()
      // Failed before the fix: Back on the Inbox led to the project again, round and round.
      // Back to Inbox is a step back, so Back now leads to where the person was before.
      await back(wrapper)
      await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/board'))
      wrapper.unmount()
    })

    it("Inbox, a project, its Risks, then the browser's Back twice", async () => {
      vi.stubGlobal('fetch', signedIn())
      const { wrapper, router } = await mountAt('/inbox')
      await go(router, '/projects/6?from=inbox&item=item-2')
      await go(router, '/risks?project=5')
      await router.replace('/risks?project=5&risk=9')
      router.back()
      await vi.waitFor(() =>
        expect(router.currentRoute.value.fullPath).toBe('/projects/6?from=inbox&item=item-2'),
      )
      router.back()
      await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/inbox'))
      await flushPromises()
      expect(wrapper.find('[data-test="back"]').exists()).toBe(false)
      wrapper.unmount()
    })

    it('Board, a project, Board by the menu, then Back and Back', async () => {
      vi.stubGlobal('fetch', signedIn())
      const { wrapper, router } = await mountAt('/board')
      await go(router, '/projects/6')
      await wrapper.get('[data-test="nav-board"]').trigger('click')
      await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/board'))
      await flushPromises()
      await back(wrapper)
      await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/projects/6'))
      await flushPromises()
      await back(wrapper)
      await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/board'))
      await flushPromises()
      expect(wrapper.find('[data-test="back"]').exists()).toBe(false)
      wrapper.unmount()
    })

    it('an Inbox item linking to a status report, then Back to Inbox', async () => {
      vi.stubGlobal('fetch', signedIn())
      const { wrapper, router } = await mountAt('/inbox')
      await go(router, '/projects/6/status-reports?report=2&from=inbox&item=report-2')
      expect(wrapper.find('[data-test="back"]').exists()).toBe(false)
      await wrapper.get('[data-test="back-to-inbox"]').trigger('click')
      await vi.waitFor(() =>
        expect(router.currentRoute.value.fullPath).toBe('/inbox?open=report-2'),
      )
      await flushPromises()
      // Failed before the fix: the Inbox showed Back, leading to the status report again.
      // The Inbox the person started on has no earlier page, so no Back.
      expect(wrapper.find('[data-test="back"]').exists()).toBe(false)
      wrapper.unmount()
    })

    it('Back to Inbox on a page opened straight from a link is a new visit to the Inbox', async () => {
      vi.stubGlobal('fetch', signedIn())
      const { wrapper, router } = await mountAt('/projects/6/status-reports?from=inbox&item=r-2')
      await wrapper.get('[data-test="back-to-inbox"]').trigger('click')
      await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/inbox?open=r-2'))
      await flushPromises()
      await back(wrapper)
      await vi.waitFor(() =>
        expect(router.currentRoute.value.fullPath).toBe(
          '/projects/6/status-reports?from=inbox&item=r-2',
        ),
      )
      wrapper.unmount()
    })
  })
})
