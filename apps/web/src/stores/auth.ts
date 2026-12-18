import { defineStore } from 'pinia'

import { apiFetch } from '../lib/api'

export interface User {
  id: number
  email: string
  display_name: string
  role: string
  // What this role may do, from the API's permissions table (app/authz.py). The web only uses it
  // to hide things; the API checks every request.
  actions: string[]
}

export const LOGIN_FAILED = 'Invalid email or password.'

// A tab rechecks who is signed in when it becomes visible or regains focus, at most this often.
export const RECHECK_MS = 10_000

export type RecheckResult = 'same' | 'switched' | 'signed-out' | 'skipped' | 'error'

// Overlapping rechecks share one request.
let inflight: Promise<RecheckResult> | null = null

export const useAuthStore = defineStore('auth', {
  state: () => ({
    user: null as User | null,
    // True once we have asked the API who is signed in.
    checked: false,
    sessionExpired: false,
    // Set when a recheck found another person signed in to this browser (item 11.4).
    switchedTo: null as User | null,
    // Bumped by the router once it has reopened the page in view after a switch, so that page is
    // rebuilt and loads as the new person (never before the guard has checked their role).
    switches: 0,
    lastCheckedAt: 0,
  }),
  getters: {
    isAuthenticated: (state) => state.user !== null,
    can: (state) => (action: string) => state.user?.actions?.includes(action) ?? false,
  },
  actions: {
    async fetchMe() {
      try {
        const response = await apiFetch('/api/v1/auth/me', { handle401: false })
        this.user = response.ok ? ((await response.json()) as User) : null
      } catch {
        this.user = null
      }
      this.checked = true
      this.lastCheckedAt = Date.now()
      return this.user
    },
    // Asks the API again who this browser's session belongs to. Another sign-in in the same
    // browser replaces the shared cookie, so the person may have changed since the page loaded.
    async recheck({ force = false } = {}): Promise<RecheckResult> {
      if (inflight) return inflight
      if (!this.user) return 'skipped'
      if (!force && Date.now() - this.lastCheckedAt < RECHECK_MS) return 'skipped'
      this.lastCheckedAt = Date.now()
      inflight = (async (): Promise<RecheckResult> => {
        try {
          // A 401 goes to the usual handler: the expired-session flow.
          const response = await apiFetch('/api/v1/auth/me')
          if (response.status === 401) return 'signed-out'
          if (!response.ok) return 'error'
          const me = (await response.json()) as User
          if (!this.user || me.id === this.user.id) return 'same'
          this.user = me
          this.switchedTo = me
          return 'switched'
        } catch {
          return 'error'
        }
      })().finally(() => {
        inflight = null
      })
      return inflight
    },
    async login(email: string, password: string) {
      const response = await apiFetch('/api/v1/auth/login', {
        method: 'POST',
        body: JSON.stringify({ email, password }),
        handle401: false,
      })
      if (!response.ok) throw new Error(LOGIN_FAILED)
      this.user = (await response.json()) as User
      this.checked = true
      this.sessionExpired = false
      this.switchedTo = null
      this.lastCheckedAt = Date.now()
      return this.user
    },
    async logout() {
      try {
        await apiFetch('/api/v1/auth/logout', { method: 'POST', handle401: false })
      } catch {
        // Unreachable API: still sign out locally; the session expires on its own.
      }
      this.user = null
      this.checked = true
      this.sessionExpired = false
      this.switchedTo = null
    },
    markExpired() {
      this.user = null
      this.checked = true
      this.sessionExpired = true
      this.switchedTo = null
    },
  },
})
