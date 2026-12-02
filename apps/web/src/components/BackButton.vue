<script setup lang="ts">
import { computed } from 'vue'
import { type RouteLocationRaw, useRoute, useRouter } from 'vue-router'

import { backTrail, goBack } from '../lib/back'

// Back, at the top left of every page but Home (item 7.9). It returns to the page the person
// came from in this app, with that page's query. With no earlier page (opened from a bookmark or
// a new tab) it goes to `parent`, the page above it in the breadcrumb trail, and says where; with
// neither it is not shown. On a page opened from the Inbox (`?from=inbox`) Back would lead to the
// Inbox, so only Back to Inbox shows, which returns with the same item expanded (`?item=<key>`
// becomes `?open=<key>`).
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

function back() {
  if (previous.value !== null) goBack(router, previous.value)
  else if (props.parent) router.push(props.parent.to)
}
</script>

<template>
  <v-btn
    v-if="toInbox"
    :to="toInbox"
    variant="text"
    color="primary"
    prepend-icon="$prev"
    class="px-1 mb-1 d-print-none"
    data-test="back-to-inbox"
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
