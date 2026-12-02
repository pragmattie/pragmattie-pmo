<script setup lang="ts">
import { computed } from 'vue'
import type { RouteLocationRaw } from 'vue-router'

import BackButton from './BackButton.vue'

// The way back from a detail page: a breadcrumb trail from its menu page (for example
// Projects › Harbor Analytics › Risks) under Back (item 7.9), whose fallback is the crumb above
// the page; on a page opened from the Inbox, Back to Inbox instead.
export interface Crumb {
  title: string
  to?: RouteLocationRaw
}

const props = defineProps<{ crumbs: Crumb[] }>()

// The crumb above the page, where Back goes with no earlier page in this app.
const parent = computed(() => {
  const above = props.crumbs[props.crumbs.length - 2]
  return above?.to ? { title: above.title, to: above.to } : null
})
// The last crumb is the page itself, so it is not a link.
const items = computed(() =>
  props.crumbs.map((crumb, index) => ({
    title: crumb.title,
    to: index < props.crumbs.length - 1 ? crumb.to : undefined,
    disabled: index === props.crumbs.length - 1,
  })),
)
</script>

<template>
  <div class="mb-2" data-test="page-trail">
    <BackButton :parent="parent" />
    <v-breadcrumbs :items="items" divider="›" class="px-0 py-1" data-test="breadcrumbs" />
  </div>
</template>
