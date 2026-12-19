<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  isNavigationFailure,
  NavigationFailureType,
  type RouteLocationRaw,
  useRoute,
  useRouter,
} from 'vue-router'
import { useDisplay } from 'vuetify'

import { waitingText } from './lib/inbox'
import { mayOpen, menuItemFor, NAV_ITEMS } from './lib/nav'
import { checkSession, hasView } from './router'

import { useAuthStore } from './stores/auth'
import { useInboxStore } from './stores/inbox'
import { usePresentingStore } from './stores/presenting'

const auth = useAuthStore()
const inbox = useInboxStore()
const presenting = usePresentingStore()
const router = useRouter()
const route = useRoute()
// At phone width the menu folds away behind a button so pages get the full screen.
const { smAndDown } = useDisplay()
const menuOpen = ref(!smAndDown.value)
watch(smAndDown, (small) => (menuOpen.value = !small))
// Only the pages this role may use and that have a view; the API still refuses anything else.
const navItems = computed(() =>
  NAV_ITEMS.filter((item) => hasView(item.name) && mayOpen(item.action, auth.can)),
)
// The menu item to highlight, on a detail page too (Projects for a project, Intake for a request).
const current = computed(() => menuItemFor(route.name as string | undefined))
// The inbox dot shows while anything waits on the signed-in person; its label keeps the count.
const waiting = computed(() => inbox.count ?? 0)
// A menu click is a fresh visit to that section's front page (item 11.8): the page is rebuilt
// once the navigation goes through, even when it is the page already open, so no filter, drawer or
// expanded item stays. The count changes in the same tick as the route, so the page builds once.
const menuVisits = ref(0)
// The address the menu click is going to, while that one navigation is under way: only its own
// arrival counts, so a row link, Back or a navigation that overtakes the click never rebuilds.
let menuTarget: string | null = null
function menuClick(event: MouseEvent | KeyboardEvent, to: RouteLocationRaw) {
  // A click that opens a new tab or window leaves this page as it is.
  const button = 'button' in event ? event.button : 0
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || button !== 0) return
  // The menu makes the navigation itself, so it knows when that navigation has ended.
  event.preventDefault()
  menuVisit(to)
}
async function menuVisit(to: RouteLocationRaw) {
  try {
    menuTarget = router.resolve(to).fullPath
    const failure = await router.push(to)
    if (isNavigationFailure(failure, NavigationFailureType.duplicated)) {
      // The page already open: no guard ran, so visit it again with its own guards asked first
      // (unsaved edits), and that forced visit decides.
      const here = router.currentRoute.value
      menuTarget = here.fullPath
      await router.replace({ path: here.path, query: here.query, hash: here.hash, force: true })
    }
  } finally {
    menuTarget = null
  }
}
const stopMenuVisits = router.afterEach((to, _from, failure) => {
  // Only a navigation that went through rebuilds the page: one a guard cancelled (Cancel in
  // "Save your edits first?") or another navigation overtook leaves the page and its edits.
  if (!failure && menuTarget !== null && to.fullPath === menuTarget) menuVisits.value += 1
})
onUnmounted(stopMenuVisits)
// The offer page prints as one slide, without the header, menu or footer (item 10.3).
const printBare = computed(() => route.name === 'offer')
// The inbox count polls while someone is signed in (paused while the tab is hidden).
watch(
  () => auth.user?.id,
  (id) => {
    if (id === undefined) {
      inbox.stopPolling()
      inbox.count = null
    } else {
      inbox.startPolling()
    }
  },
  { immediate: true },
)
onUnmounted(() => inbox.stopPolling())

// Another sign-in in this browser replaces the shared session, so check again when the tab is
// back in view (throttled in the store).
function onVisible() {
  if (!document.hidden) checkSession(router)
}
function onFocus() {
  checkSession(router)
}
onMounted(() => {
  document.addEventListener('visibilitychange', onVisible)
  window.addEventListener('focus', onFocus)
})
onUnmounted(() => {
  document.removeEventListener('visibilitychange', onVisible)
  window.removeEventListener('focus', onFocus)
})
// "project_manager" reads "Project manager".
function roleLabel(role: string) {
  const words = role.replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

async function logout() {
  await auth.logout()
  await router.push({ name: 'login' })
}
</script>

<template>
  <v-app>
    <v-app-bar v-if="!presenting.on" color="primary" flat :class="{ 'd-print-none': printBare }">
      <v-app-bar-nav-icon
        v-if="auth.user && smAndDown"
        aria-label="Menu"
        data-test="menu-toggle"
        @click="menuOpen = !menuOpen"
      />
      <v-app-bar-title data-test="brand">PragMattie PMO</v-app-bar-title>
      <template v-if="auth.user">
        <span class="text-body-2 mr-2" data-test="user-name">{{ auth.user.display_name }}</span>
        <v-btn variant="outlined" class="mr-2" data-test="logout" @click="logout">Sign out</v-btn>
      </template>
    </v-app-bar>
    <v-navigation-drawer
      v-if="auth.user && !presenting.on"
      v-model="menuOpen"
      :class="{ 'd-print-none': printBare }"
      :permanent="!smAndDown"
      :temporary="smAndDown"
      data-test="nav"
    >
      <v-list nav>
        <v-list-item
          :to="{ name: 'home' }"
          title="Home"
          exact
          data-test="nav-home"
          @click="menuClick($event, { name: 'home' })"
        />
        <v-list-item
          v-for="item in navItems"
          :key="item.name"
          :to="{ name: item.name }"
          :title="item.title"
          :active="current === item.name"
          :data-test="`nav-${item.name}`"
          @click="menuClick($event, { name: item.name })"
        >
          <template v-if="item.name === 'inbox' && waiting > 0" #append>
            <span
              class="inbox-dot"
              role="img"
              :aria-label="waitingText(waiting)"
              data-test="inbox-dot"
            />
          </template>
        </v-list-item>
      </v-list>
    </v-navigation-drawer>
    <v-main :class="{ 'print-bare': printBare }">
      <v-alert
        v-if="auth.switchedTo"
        type="warning"
        variant="tonal"
        rounded="0"
        closable
        class="d-print-none"
        data-test="session-switched"
        @click:close="auth.switchedTo = null"
      >
        This browser is now signed in as {{ auth.switchedTo.display_name }}
        ({{ roleLabel(auth.switchedTo.role) }}). Each person needs their own browser profile.
      </v-alert>
      <!-- Rebuilt when another person takes over the session, so the page loads as them, and on
           a menu click, so it opens on its front page. -->
      <router-view :key="`${auth.switches}:${menuVisits}`" />
    </v-main>
    <v-footer
      v-if="!presenting.on"
      app
      color="primary"
      class="justify-center text-body-2"
      :class="{ 'd-print-none': printBare }"
      data-test="footer"
    >
      &copy; PragMattie Growth Partners, LLC. All rights reserved.
      <router-link
        v-if="auth.user"
        :to="{ name: 'offer' }"
        class="footer-link ml-3"
        data-test="footer-offer"
      >
        Work with us
      </router-link>
    </v-footer>
  </v-app>
</template>

<style scoped>
.inbox-dot {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: rgb(var(--v-theme-accent));
}
.footer-link {
  color: inherit;
  text-decoration: underline;
}
@media print {
  .print-bare {
    padding: 0 !important;
  }
}
</style>
