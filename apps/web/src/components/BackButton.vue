<script setup lang="ts">
import { computed } from 'vue'
import { type RouteLocationRaw, useRoute, useRouter } from 'vue-router'

import { backTrail, goBack } from '../lib/back'

// Back, at the top left of every page but Home (item 7.9). It returns to the page the person
// came from in this app, with that page's query. With no earlier page (opened from a bookmark or
// a new tab) it goes to `parent`, the page above it in the breadcrumb trail, and says where; with
// neither it is not shown. On a page opened from the Inbox (`?from=inbox`) Back would lead to the
// Inbox, so only Back to Inbox shows, which returns with the same item expanded (`?item=<key>`
// becomes `?open=<key>`). When the Inbox is the page the person came from, Back to Inbox is a
// step back on the trail too, so a later Back leads to where they were before the Inbox rather
// than to this page again (item 11.8).
const props = defineProps<{ parent?: { title: string; to: RouteLocationRaw } | null }>()
const route = useRoute()
const router = useRouter()
const previous = computed(() => backTrail(router)?.previous.value ?? null)

const toInbox = computed(() => {
  if (route.query.from !== 'inbox') return null
  const item = route.query.item
  return { name: 'inbox', query: typeof item === 'string' && item ? { open: item } : {} }
})
const label = computed(() =>
  previous.value === null && props.parent ? `Back to ${props.parent.title}` : 'Back',
)

const inboxHref = computed(() => (toInbox.value ? router.resolve(toInbox.value).href : undefined))

function backToInbox(event: MouseEvent) {
  // A click that opens a new tab or window follows the link as it is.
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return
  if (!toInbox.value) return
  event.preventDefault()
  const target = router.resolve(toInbox.value).fullPath
  const cameFromInbox = previous.value !== null && router.resolve(previous.value).name === 'inbox'
  if (cameFromInbox) goBack(router, target)
  else router.push(target)
}

function back() {
  if (previous.value !== null) goBack(router, previous.value)
  else if (props.parent) router.push(props.parent.to)
}
</script>

<template>
  <v-btn
    v-if="toInbox"
    :href="inboxHref"
    variant="text"
    color="primary"
    prepend-icon="$prev"
    class="px-1 mb-1 d-print-none"
    data-test="back-to-inbox"
    @click="backToInbox"
  >
    Back to Inbox
  </v-btn>
  <v-btn
    v-else-if="previous !== null || parent"
    variant="text"
    color="primary"
    prepend-icon="$prev"
    class="px-1 mb-1 d-print-none"
    data-test="back"
    @click="back"
  >
    {{ label }}
  </v-btn>
</template>
