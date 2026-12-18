import type { Component } from 'vue'
import type { Router } from 'vue-router'
import { createMemoryHistory, createRouter, createWebHistory } from 'vue-router'

import { setForbiddenHandler, setUnauthorizedHandler } from '../lib/api'
import { trackBack } from '../lib/back'
import { mayOpen, NAV_ITEMS } from '../lib/nav'
import { safeRedirect } from '../lib/redirect'
import { useAuthStore } from '../stores/auth'
import AgentsView from '../views/AgentsView.vue'
import AuditView from '../views/AuditView.vue'
import BoardView from '../views/BoardView.vue'
import ClosureReportView from '../views/ClosureReportView.vue'
import DecisionsView from '../views/DecisionsView.vue'
import ExecutiveReportView from '../views/ExecutiveReportView.vue'
import HomeView from '../views/HomeView.vue'
import InboxView from '../views/InboxView.vue'
import IntakeView from '../views/IntakeView.vue'
import LoginView from '../views/LoginView.vue'
import OfferView from '../views/OfferView.vue'
import PortfolioView from '../views/PortfolioView.vue'
import ProjectView from '../views/ProjectView.vue'
import ProposalPrintView from '../views/ProposalPrintView.vue'
import RequestView from '../views/RequestView.vue'
import RisksView from '../views/RisksView.vue'
import StandardsView from '../views/StandardsView.vue'
import StatusReportsView from '../views/StatusReportsView.vue'

// Menu pages that have a real view. The rest are hidden from the menu and their address leads
// home.
const VIEWS: Record<string, Component> = {
  inbox: InboxView,
  board: BoardView,
  portfolio: PortfolioView,
  projects: ProjectView,
  intake: IntakeView,
  risks: RisksView,
  decisions: DecisionsView,
  agents: AgentsView,
  audit: AuditView,
  // Every feature and the rules it follows, for every role (item 10.2).
  standards: StandardsView,
}

export function hasView(name: string): boolean {
  return name in VIEWS
}

// Callers that share one recheck share the navigation that follows a switch too.
let reopening: Promise<void> | null = null

// Asks the API who is signed in. If another person signed in to this browser since, the current
// page opens again as them: the guard sends them home if their role cannot open it (item 11.4).
export async function checkSession(router: Router, force = false) {
  if ((await useAuthStore().recheck({ force })) !== 'switched') return
  reopening ??= reopenAsNewPerson(router).finally(() => {
    reopening = null
  })
  await reopening
}

async function reopenAsNewPerson(router: Router) {
  const from = router.currentRoute.value.fullPath
  await router.replace({ path: from, force: true })
  // Only once the guard has let the new person stay on this page is it rebuilt, so it loads as
  // them. A page their role cannot open is left for Home and never loads as them.
  if (router.currentRoute.value.fullPath === from) useAuthStore().switches += 1
}

export function makeRouter(memory = false) {
  const router = createRouter({
    history: memory ? createMemoryHistory() : createWebHistory(),
    routes: [
      { path: '/', name: 'home', component: HomeView },
      { path: '/login', name: 'login', component: LoginView, meta: { public: true } },
      ...NAV_ITEMS.map((item) =>
        hasView(item.name)
          ? {
              path: item.path,
              name: item.name,
              component: VIEWS[item.name],
              meta: { action: item.action },
            }
          : { path: item.path, name: item.name, redirect: { name: 'home' } },
      ),
      // One project request: its fields, history and the buttons its status allows.
      {
        path: '/intake/:id(\\d+)',
        name: 'request',
        component: RequestView,
        meta: { action: 'project:read' },
      },
      // One project: its brief, stakeholders, assumptions and a link to its risks.
      {
        path: '/projects/:id(\\d+)',
        name: 'project',
        component: ProjectView,
        meta: { action: 'project:read' },
      },
      // A project's status reports: its periods and one report (`?report=<id>`).
      {
        path: '/projects/:id(\\d+)/status-reports',
        name: 'status-reports',
        component: StatusReportsView,
        meta: { action: 'project:read' },
      },
      // A project's closure report, benefits at close and lessons (item 7.7).
      {
        path: '/projects/:id(\\d+)/closure',
        name: 'closure-report',
        component: ClosureReportView,
        meta: { action: 'project:read' },
      },
      // One published status report on one page (item 7.5), where a sponsor lands.
      {
        path: '/projects/:id(\\d+)/status-reports/:reportId(\\d+)/executive',
        name: 'status-report-executive',
        component: ExecutiveReportView,
        meta: { action: 'project:read' },
      },
      // PragMattie Growth Partners' consulting offer, for every signed-in user (item 10.3).
      { path: '/offer', name: 'offer', component: OfferView },
      // A print view of the approved version of a project's proposal.
      {
        path: '/projects/:id(\\d+)/proposal/print',
        name: 'proposal-print',
        component: ProposalPrintView,
        meta: { action: 'project:read' },
      },
    ],
  })

  // The pages visited in this app, for Back (item 7.9).
  trackBack(router)

  // The web only hides pages; the API enforces access on every request.
  router.beforeEach(async (to) => {
    const auth = useAuthStore()
    if (!auth.checked) await auth.fetchMe()
    if (to.meta.public) {
      return to.name === 'login' && auth.isAuthenticated ? safeRedirect(to.query.redirect) : true
    }
    if (!auth.isAuthenticated) return { name: 'login', query: { redirect: to.fullPath } }
    // A page the role cannot use is hidden from the menu; typing its address leads home.
    const action = to.meta.action as string | string[] | undefined
    if (action !== undefined && !mayOpen(action, auth.can)) return { name: 'home' }
    return true
  })

  // A 401 from any API call means the session ended: back to login with a note.
  setUnauthorizedHandler(() => {
    useAuthStore().markExpired()
    const current = router.currentRoute.value
    if (current.name === 'login') return
    router.push({ name: 'login', query: { redirect: current.fullPath, expired: '1' } })
  })

  // A 403 may mean another person signed in to this browser: check every time, before the page
  // shows its own error.
  setForbiddenHandler(() => checkSession(router, true))

  return router
}
