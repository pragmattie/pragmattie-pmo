// The way back (item 7.9): the pages a person has visited in this app, so Back returns to the
// one they came from with its query (filters, open drawer, expanded item). A page is its route
// name and params: a change to its own query (`?report=`, `?project=`) updates the page's entry
// rather than adding one, so Back always leaves the page. Only a step back shortens the trail: a
// real history pop backwards (`router.back()` or the browser's Back, told apart by the history's
// navigation information), this app's Back button, or Back to Inbox when the Inbox is the page
// before (item 11.8). Reaching the page before by a link or the
// menu is a new step, so Board, Project 5, then Board by the menu leads Back to Project 5.
// Signing in starts the trail again, so Back never leads to the sign-in page or out of the app.

import { ref, type Ref } from 'vue'
import type { RouteLocationNormalized, Router } from 'vue-router'

interface Visit {
  page: string
  fullPath: string
}

export interface BackTrail {
  // The full path of the page the person came from, or null with no earlier page in this app.
  previous: Ref<string | null>
}

const trails = new WeakMap<Router, BackTrail>()
// The full path the Back button is returning to, while that navigation is under way.
const returning = new WeakMap<Router, string>()

function pageOf(route: RouteLocationNormalized): string {
  return `${String(route.name)}:${JSON.stringify(route.params)}`
}

export function trackBack(router: Router): BackTrail {
  const visits: Visit[] = []
  const trail: BackTrail = { previous: ref(null) }
  // The history calls its listeners only on a pop (the browser's Back or Forward, or
  // `router.back()`), before the navigation that pop starts; `afterEach` reads and clears it.
  let poppedBack = false
  router.options.history.listen((_to, _from, info) => {
    poppedBack = String(info.direction) === 'back'
  })
  router.afterEach((to, _from, failure) => {
    const stepBack = poppedBack || returning.get(router) === to.fullPath
    poppedBack = false
    returning.delete(router)
    if (failure) return
    if (to.meta.public) {
      visits.length = 0
    } else {
      const visit = { page: pageOf(to), fullPath: to.fullPath }
      const top = visits.length - 1
      if (top >= 0 && visits[top].page === visit.page) {
        visits[top] = visit
      } else if (stepBack && top >= 1 && visits[top - 1].page === visit.page) {
        // Back to the page before: the trail steps back with it.
        visits.pop()
        visits[top - 1] = visit
      } else {
        visits.push(visit)
      }
    }
    trail.previous.value = visits.length > 1 ? visits[visits.length - 2].fullPath : null
  })
  trails.set(router, trail)
  return trail
}

export function backTrail(router: Router): BackTrail | undefined {
  return trails.get(router)
}

// Return to `previous`: a step back in the browser's history when that is where it leads, so the
// history doesn't grow; otherwise a new visit to it. Either way the trail steps back with it.
// Neither re-sends a form.
export function goBack(router: Router, previous: string): void {
  returning.set(router, previous)
  if (router.options.history.state.back === previous) router.back()
  else router.push(previous)
}
