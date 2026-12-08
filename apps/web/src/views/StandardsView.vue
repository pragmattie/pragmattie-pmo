<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import BackButton from '../components/BackButton.vue'
import StandardsLens from '../components/StandardsLens.vue'
import { menuItemFor } from '../lib/nav'
import { byMilestone, ruleText } from '../lib/standards'
import { useStandardsStore } from '../stores/standards'

// The Standards page (item 10.2): every feature in docs/standards-map.yaml grouped by milestone,
// with the rules it follows, its notes and links to the screens it shows up on. Filter by rule
// with `?rule=R5`. Read-only; every role may open it (standards:read).
const store = useStandardsStore()
const route = useRoute()
const router = useRouter()

// Pages that open without an id. A screen that needs one (a project, a request) links to the
// menu page it is opened from instead, or is only named if it has none.
const LINKABLE = new Set(
  router
    .getRoutes()
    .filter((r) => r.name && !r.path.includes(':'))
    .map((r) => r.name as string),
)

function screenLink(name: string): string | null {
  if (LINKABLE.has(name)) return name
  const parent = menuItemFor(name)
  return parent && LINKABLE.has(parent) ? parent : null
}

const rule = computed<string | null>(() => {
  const value = route.query.rule
  const known = store.standards?.rules.some((r) => r.id === value)
  return typeof value === 'string' && known ? value : null
})

const groups = computed(() =>
  store.standards ? byMilestone(store.standards.features, rule.value) : [],
)

const ruleItems = computed(() =>
  (store.standards?.rules ?? []).map((r) => ({
    value: r.id,
    title: ruleText(store.standards!, r.id),
  })),
)

function setRule(value: string | null) {
  router.replace({ query: value ? { ...route.query, rule: value } : {} })
}

function screenTitle(name: string): string {
  return store.standards?.screens[name] ?? name
}

onMounted(() => store.load())
</script>

<template>
  <v-container class="py-8">
    <BackButton />
    <div class="d-flex flex-wrap align-center ga-2 mb-2">
      <h1 class="text-h4 text-primary" data-test="page-title">Standards</h1>
      <v-spacer />
      <StandardsLens screen="standards" />
    </div>
    <p class="text-body-1 mb-4">
      Each feature and the rules it follows, from our own project rules.
    </p>
    <v-progress-linear v-if="store.loading" indeterminate class="mb-4" />
    <v-alert v-else-if="store.error" type="error" variant="tonal" data-test="standards-error">
      {{ store.error }}
      <v-btn variant="text" size="small" data-test="standards-retry" @click="store.load()">
        Try again
      </v-btn>
    </v-alert>
    <template v-else-if="store.standards">
      <v-select
        :model-value="rule"
        :items="ruleItems"
        label="Rule"
        clearable
        density="compact"
        class="mb-4"
        style="max-width: 640px"
        data-test="rule-filter"
        @update:model-value="setRule"
      />
      <p v-if="!groups.length" data-test="standards-empty">No feature follows this rule.</p>
      <section
        v-for="group in groups"
        :key="group.milestone"
        class="mb-6"
        :data-test="`milestone-${group.milestone}`"
      >
        <h2 class="text-h6 mb-2">{{ group.milestone }}</h2>
        <v-card
          v-for="feature in group.features"
          :key="feature.id"
          variant="outlined"
          class="mb-2"
          :data-test="`feature-${feature.id}`"
        >
          <v-card-title class="text-subtitle-1">{{ feature.title }}</v-card-title>
          <v-card-text>
            <div class="d-flex flex-wrap ga-1 mb-2">
              <v-chip
                v-for="id in feature.rules"
                :key="id"
                size="small"
                :title="ruleText(store.standards, id)"
                data-test="feature-rule"
              >
                {{ ruleText(store.standards, id) }}
              </v-chip>
              <span v-if="!feature.rules.length" class="text-medium-emphasis">
                No rule applies.
              </span>
            </div>
            <p v-if="feature.notes" class="mb-2">{{ feature.notes }}</p>
            <div v-if="feature.screens.length" class="text-body-2" data-test="feature-screens">
              Shown on:
              <template v-for="(name, index) in feature.screens" :key="name">
                <router-link
                  v-if="screenLink(name)"
                  :to="{ name: screenLink(name)! }"
                  :data-test="`screen-link-${name}`"
                >
                  {{ screenTitle(name) }}
                </router-link>
                <span v-else :data-test="`screen-name-${name}`">{{ screenTitle(name) }}</span>
                <span v-if="index < feature.screens.length - 1">, </span>
              </template>
            </div>
          </v-card-text>
        </v-card>
      </section>
    </template>
  </v-container>
</template>
