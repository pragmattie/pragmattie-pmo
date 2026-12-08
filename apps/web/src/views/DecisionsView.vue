<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useDisplay } from 'vuetify'

import BackButton from '../components/BackButton.vue'
import StandardsLens from '../components/StandardsLens.vue'
import {
  ACTOR_COLORS,
  ACTOR_KINDS,
  actorText,
  type Decision,
  decisionApi,
  type DecisionFilters,
  type DecisionPage,
  filtersFromQuery,
  filtersToQuery,
  NOT_IN_VIEW,
  PAGE_SIZE,
  recordFields,
  refFromQuery,
  sameQuery,
  subjectLink,
} from '../lib/decisions'
import { parseUtc } from '../lib/inbox'

// The decision log (item 8.2): every decision about a request or project, by a person, an agent,
// the simulated client or reviewer, or imported from v1, newest first. The filters live in the
// address, so Back, a bookmark and a project's "Decisions" link keep them. An entry opens to the
// record behind it. Read-only: the Audit page stays the raw record. The API limits a sponsor or
// project manager to their own projects. A link with `?ref=` (the Agents page's run links) opens
// the page holding that decision, within the current filters, and its record; when it isn't in
// the reader's view the log says so.
const route = useRoute()
const router = useRouter()
const display = useDisplay()

const found = ref<DecisionPage | null>(null)
const error = ref('')
const loading = ref(false)
const exporting = ref(false)
const page = ref(1)
const filters = computed(() => filtersFromQuery(route.query))
const drawerOpen = ref(false)
const selected = ref<Decision | null>(null)
// The decision a link asked to open, until the load that looks for it; and whether it wasn't found.
let wanted = refFromQuery(route.query)
let skipPageLoad = false
const notInView = ref(false)
let latest = 0

const headers = [
  { title: 'When', key: 'when', sortable: false },
  { title: 'Decision', key: 'summary', sortable: false },
  { title: 'Subject', key: 'subject', sortable: false },
  { title: 'Who', key: 'actor', sortable: false },
  { title: 'Outcome', key: 'outcome', sortable: false },
]

function failed(err: unknown): string {
  return err instanceof Error ? err.message : 'Something went wrong. Please try again.'
}

const when = (value: string) => parseUtc(value).toLocaleString()

async function load() {
  const asked = ++latest
  loading.value = true
  const ref = wanted
  try {
    const result = await decisionApi.list(filters.value, page.value, PAGE_SIZE, ref)
    if (asked !== latest) return
    found.value = result
    error.value = ''
    if (ref) showRef(result)
  } catch (err) {
    if (asked === latest) error.value = failed(err)
  } finally {
    if (asked === latest) loading.value = false
  }
}

// A filter change updates the address (the page's own entry, so Back still leaves the page).
function setFilter<K extends keyof DecisionFilters>(key: K, value: DecisionFilters[K]) {
  const query = filtersToQuery({ ...filters.value, [key]: value || null })
  if (!sameQuery(query, filtersToQuery(filters.value))) router.replace({ query })
}

function clearFilters() {
  router.replace({ query: {} })
}

async function exportCsv() {
  exporting.value = true
  try {
    await decisionApi.download(filters.value)
  } catch (err) {
    error.value = failed(err)
  } finally {
    exporting.value = false
  }
}

// Go to the page the API found the asked-for decision on and open it, or say it isn't in view.
function showRef(result: DecisionPage) {
  wanted = null
  const row = result.ref_found ? result.items.find((d) => d.source_ref === result.ref) : undefined
  notInView.value = !row
  if (!row) {
    if (page.value !== 1) {
      skipPageLoad = true
      page.value = 1
    }
    return
  }
  const at = Math.floor(result.offset / PAGE_SIZE) + 1
  if (page.value !== at) {
    skipPageLoad = true
    page.value = at
  }
  open(row)
}

function open(row: Decision) {
  selected.value = row
  drawerOpen.value = true
}

// A change of filter goes back to the first page.
watch(
  () => JSON.stringify(filtersToQuery(filters.value)),
  () => {
    notInView.value = false
    if (page.value !== 1) page.value = 1
    else load()
  },
  { immediate: true },
)
watch(page, () => {
  if (skipPageLoad) skipPageLoad = false
  else load()
})
// Another decision asked for while the log is open (a link to it from this page's address).
watch(
  () => refFromQuery(route.query),
  (ref) => {
    if (!ref) return
    wanted = ref
    load()
  },
)

const projectChoices = computed(() => [
  { title: 'Every project', value: null },
  ...(found.value?.projects ?? []).map((p) => ({ title: p.name, value: p.id })),
])
const kindChoices = computed(() => [
  { title: 'Every kind', value: null },
  ...(found.value?.kinds ?? []).map((k) => ({ title: k.title, value: k.id })),
])
const outcomeChoices = computed(() => [
  { title: 'Any outcome', value: null },
  ...(found.value?.outcomes ?? []).map((o) => ({ title: o.title, value: o.id })),
])
// An outcome in plain words, as the API names it.
const outcomeTitle = (id: string) => found.value?.outcomes.find((o) => o.id === id)?.title ?? id
const whoChoices =[{ title: 'Anyone', value: null }, ...ACTOR_KINDS]
const details = computed(() => (selected.value ? recordFields(selected.value) : []))
</script>

<template>
  <v-container fluid class="py-6 px-4">
    <BackButton />
    <div class="d-flex align-center mb-2">
      <h1 class="text-h4 text-primary" data-test="page-title">Decisions</h1>
      <v-spacer />
      <StandardsLens screen="decisions" />
      <v-btn
        variant="outlined"
        :loading="exporting"
        data-test="decisions-export"
        @click="exportCsv"
      >
        Export CSV
      </v-btn>
    </div>
    <p class="text-body-2 text-medium-emphasis mb-4">
      Every decision taken about a request or project, newest first: who decided, when, on what
      and with what outcome. Open an entry for the record behind it.
    </p>

    <v-alert v-if="error" type="error" variant="tonal" class="mb-4" data-test="decisions-error">
      {{ error }}
    </v-alert>
    <v-alert
      v-if="notInView"
      type="info"
      variant="tonal"
      class="mb-4"
      closable
      data-test="decisions-not-in-view"
      @click:close="notInView = false"
    >
      {{ NOT_IN_VIEW }}
    </v-alert>

    <v-row density="compact" class="mb-2">
      <v-col cols="12" sm="6" md="3">
        <v-select
          :model-value="filters.project"
          label="Project"
          :items="projectChoices"
          hide-details
          density="compact"
          data-test="filter-project"
          @update:model-value="(v: number | null) => setFilter('project', v)"
        />
      </v-col>
      <v-col cols="12" sm="6" md="2">
        <v-select
          :model-value="filters.kind"
          label="Kind of decision"
          :items="kindChoices"
          hide-details
          density="compact"
          data-test="filter-kind"
          @update:model-value="(v: string | null) => setFilter('kind', v)"
        />
      </v-col>
      <v-col cols="12" sm="6" md="2">
        <v-select
          :model-value="filters.who"
          label="Who"
          :items="whoChoices"
          hide-details
          density="compact"
          data-test="filter-who"
          @update:model-value="(v: DecisionFilters['who']) => setFilter('who', v)"
        />
      </v-col>
      <v-col cols="12" sm="6" md="2">
        <v-select
          :model-value="filters.outcome"
          label="Outcome"
          :items="outcomeChoices"
          hide-details
          density="compact"
          data-test="filter-outcome"
          @update:model-value="(v: string | null) => setFilter('outcome', v)"
        />
      </v-col>
      <v-col cols="6" md="1">
        <v-text-field
          :model-value="filters.date_from ?? ''"
          label="From"
          type="date"
          hide-details
          density="compact"
          data-test="filter-from"
          @update:model-value="(v: string) => setFilter('date_from', v || null)"
        />
      </v-col>
      <v-col cols="6" md="1">
        <v-text-field
          :model-value="filters.date_to ?? ''"
          label="To"
          type="date"
          hide-details
          density="compact"
          data-test="filter-to"
          @update:model-value="(v: string) => setFilter('date_to', v || null)"
        />
      </v-col>
      <v-col cols="12" md="1" class="d-flex align-center">
        <v-btn variant="text" data-test="filter-clear" @click="clearFilters">Clear</v-btn>
      </v-col>
    </v-row>

    <v-data-table-server
      v-model:page="page"
      :items-per-page="PAGE_SIZE"
      :items-per-page-options="[PAGE_SIZE]"
      :headers="headers"
      :items="found?.items ?? []"
      :items-length="found?.total ?? 0"
      :loading="loading"
      item-value="source_ref"
      mobile-breakpoint="sm"
      hover
      no-data-text="No decisions match."
      data-test="decisions-table"
      @click:row="(_event: Event, row: { item: Decision }) => open(row.item)"
    >
      <template #[`item.when`]="{ item }">
        <span :data-test="`decision-${item.source_ref}`">{{ when(item.when) }}</span>
      </template>
      <template #[`item.summary`]="{ item }">
        <div>{{ item.summary }}</div>
        <div class="text-caption text-medium-emphasis">{{ item.kind_title }}</div>
      </template>
      <template #[`item.subject`]="{ item }">
        <router-link
          v-if="subjectLink(item)"
          :to="subjectLink(item)!"
          :data-test="`subject-link-${item.source_ref}`"
          @click.stop
        >
          {{ item.subject_title }}
        </router-link>
        <span v-else>{{ item.subject_title }}</span>
        <div v-if="item.project_name" class="text-caption text-medium-emphasis">
          {{ item.project_name }}
        </div>
      </template>
      <template #[`item.actor`]="{ item }">
        <v-chip
          size="small"
          variant="tonal"
          :color="ACTOR_COLORS[item.actor_kind]"
          :data-test="`actor-${item.source_ref}`"
        >
          {{ actorText(item) }}
        </v-chip>
      </template>
      <template #[`item.outcome`]="{ item }">{{ outcomeTitle(item.outcome) }}</template>
    </v-data-table-server>

    <v-navigation-drawer
      v-model="drawerOpen"
      location="end"
      temporary
      :width="display.xs.value ? display.width.value : 480"
      data-test="decision-drawer"
    >
      <div v-if="selected" class="pa-4" data-test="decision-detail">
        <div class="d-flex align-start mb-2">
          <h2 class="text-h6 flex-grow-1">{{ selected.summary }}</h2>
          <v-btn
            icon="$close"
            variant="text"
            size="small"
            aria-label="Close details"
            @click="drawerOpen = false"
          />
        </div>
        <p class="text-caption text-medium-emphasis mb-2">
          {{ when(selected.when) }} · {{ selected.kind_title }} · {{ selected.subject_title }}
        </p>
        <dl class="decision-fields">
          <template v-for="[name, value] in details" :key="name">
            <dt class="text-caption text-medium-emphasis">{{ name }}</dt>
            <dd class="text-body-2 mb-2" :data-test="`decision-field-${name}`">{{ value }}</dd>
          </template>
        </dl>
      </div>
    </v-navigation-drawer>
  </v-container>
</template>

<style scoped>
.decision-fields dd {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-family: inherit;
}
</style>
