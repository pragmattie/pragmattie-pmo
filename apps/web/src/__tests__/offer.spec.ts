import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App.vue'
import offer from '../content/offer.json'
import { makeVuetify } from '../plugins/vuetify'
import { makeRouter } from '../router'

global.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
}
vi.stubGlobal('visualViewport', new EventTarget())

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function fakeApi(signedIn = true) {
  const user = { id: 3, email: 'viewer@pmo.example', display_name: 'Vic Viewer', role: 'viewer' }
  return vi.fn(async (input: string) => {
    const path = new URL(input, 'http://localhost').pathname
    if (path === '/api/v1/auth/me') {
      return signedIn ? json({ ...user, actions: [] }) : json({ detail: 'not signed in' }, 401)
    }
    if (path === '/api/v1/inbox/count') return json({ count: 0 })
    return json({ detail: `unexpected ${path}` }, 404)
  })
}

async function mountAt(path: string, signedIn = true) {
  vi.stubGlobal('fetch', fakeApi(signedIn))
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

describe('the consulting-offer page', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
  })

  it('opens from the footer link for a signed-in user, whatever their actions', async () => {
    const { wrapper, router } = await mountAt('/')
    await wrapper.get('[data-test="footer-offer"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/offer')
    expect(wrapper.find('[data-test="offer-page"]').exists()).toBe(true)
  })

  it('has no footer link and no page without signing in', async () => {
    const { wrapper, router } = await mountAt('/offer', false)
    expect(router.currentRoute.value.name).toBe('login')
    expect(wrapper.find('[data-test="footer-offer"]').exists()).toBe(false)
  })

  it('renders every field from the content file', async () => {
    const { wrapper } = await mountAt('/offer')
    expect(wrapper.get('[data-test="offer-headline"]').text()).toBe(offer.headline)
    expect(offer.offers).toHaveLength(3)
    offer.offers.forEach((item, index) => {
      const card = wrapper.get(`[data-test="offer-${index}"]`)
      expect(card.get('[data-test="offer-title"]').text()).toBe(item.title)
      expect(card.get('[data-test="offer-text"]').text()).toBe(item.text)
    })
    expect(wrapper.find('[data-test="offer-3"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="offer-how"]').text()).toBe(offer.howWeWork)
    const contact = wrapper.get('[data-test="offer-contact"]').text()
    for (const part of [offer.contact.name, offer.contact.role, offer.contact.company]) {
      expect(contact).toContain(part)
    }
    const email = wrapper.get('[data-test="offer-email"]')
    expect(email.text()).toBe(offer.contact.email)
    expect(email.attributes('href')).toBe(`mailto:${offer.contact.email}`)
  })

  it('uses the text given in the issue', () => {
    expect(offer.headline).toBe("Let's govern your agentic delivery together")
    expect(offer.offers.map((item) => item.title)).toEqual([
      'PM and process consulting',
      'A scoped pilot',
      'Keynote or workshop',
    ])
    expect(offer.contact.email).toBe('geoff@pragmattie.com')
  })

  it('hides the header, menu and footer while presenting, and Escape restores them', async () => {
    const { wrapper } = await mountAt('/offer')
    expect(wrapper.find('[data-test="brand"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="nav"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="footer"]').exists()).toBe(true)

    await wrapper.get('[data-test="offer-present"]').trigger('click')
    expect(wrapper.find('[data-test="brand"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="nav"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="footer"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="offer-present"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="offer-headline"]').text()).toBe(offer.headline)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(wrapper.find('[data-test="brand"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="nav"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="footer"]').exists()).toBe(true)
  })

  it('marks the app bar, menu and footer to be left out of the printout on /offer', async () => {
    const { wrapper, router } = await mountAt('/offer')
    const chrome = ['.v-app-bar', '[data-test="nav"]', '[data-test="footer"]']
    for (const selector of chrome) {
      expect(wrapper.get(selector).classes()).toContain('d-print-none')
    }
    await router.push('/')
    await flushPromises()
    for (const selector of chrome) {
      expect(wrapper.get(selector).classes()).not.toContain('d-print-none')
    }
  })

  it('names its landscape @page, so it never applies to other pages', () => {
    const here = dirname(fileURLToPath(import.meta.url))
    const source = readFileSync(resolve(here, '../views/OfferView.vue'), 'utf8').replace(
      /\/\*[\s\S]*?\*\//g,
      '',
    )
    const rules = [...source.matchAll(/@page\b\s*([^{]*)\{/g)].map((match) => match[1].trim())
    expect(rules).toEqual(['offer'])
    expect(source).toMatch(/\.offer-page\s*\{\s*page:\s*offer;/)
  })

  it('brings the app chrome back on leaving the page while presenting', async () => {
    const { wrapper, router } = await mountAt('/offer')
    await wrapper.get('[data-test="offer-present"]').trigger('click')
    await router.push('/')
    await flushPromises()
    expect(wrapper.find('[data-test="brand"]').exists()).toBe(true)
  })
})
