<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import BackButton from '../components/BackButton.vue'
import StandardsLens from '../components/StandardsLens.vue'
import {
  ATTENTION_WORDS,
  budgetText,
  escalationText,
  filtersFromQuery,
  filtersToQuery,
  gateText,
  HEALTH_CHOICES,
  healthText,
  links,
  type PortfolioFilters,
  type PortfolioSummary,
  portfolioApi,
  RATING_COLORS,
  rowsIn,
  sameQuery,
  scheduleText,
  STAGES,
} from '../lib/portfolio'
import { bandColor } from '../lib/risks'

// The portfolio dashboard (item 8.1): every project's health on one page, grouped by stage, so a
// sponsor or executive can tell which need attention without opening each one. The filters live
// in the address, so Back and a bookmark keep them. Read-only: each row and figure links to the
// page it comes from, where a person acts.
const route = useRoute()
const router = useRouter()

const summary = ref<PortfolioSummary | null>(null)
const error = ref('')
const loading = ref(false)
const filters = computed(() => filtersFromQuery(route.query))
// Each load takes the next number; an older response is dropped.
let latest = 0

function failed(err: unknown): string {
  return err instanceof Error ? err.message : 'Something went wrong. Please try again.'
}

async function load() {
  const asked = ++latest
  loading.value = true
  try {
    const found = await portfolioApi.summary(filters.value)
    if (asked !== latest) return
    summary.value = found
    error.value = ''
  } catch (err) {
    if (asked === latest) error.value = failed(err)
  } finally {
    if (asked === latest) loading.value = false
  }
}

// A filter change updates the address (the page's own entry, so Back still leaves the page).
function setFilter<K extends keyof PortfolioFilters>(key: K, value: PortfolioFilters[K]) {
  const query = filtersToQuery({ ...filters.value, [key]: value })
  if (!sameQuery(query, filtersToQuery(filters.value))) router.replace({ query })
}

watch(
  () => JSON.stringify(filtersToQuery(filters.value)),
  () => load(),
  { immediate: true },
)

const sponsorChoices = computed(() => [
  { title: 'Every sponsor', value: null },
  ...(summary.value?.sponsors ?? []).map((s) => ({ title: s, value: s })),
])
const managerChoices = computed(() => [
  { title: 'Every project manager', value: null },
  ...(summary.value?.project_managers ?? []).map((p) => ({ title: p, value: p })),
])
const stageChoices = [
  { title: 'Every stage', value: null },
  ...STAGES.map((s) => ({ title: s.title, value: s.id })),
]
const shownStages = computed(() =>
  STAGES.filter((s) => summary.value && rowsIn(summary.value, s.id).length),
)
</script>

<template>
  <v-container fluid class="py-6 px-4">
    <BackButton />
    <div class="d-flex align-center mb-4">
      <h1 class="text-h4 text-primary">Portfolio</h1>
      <v-spacer />
      <StandardsLens screen="portfolio" />
      <v-btn variant="text" :loading="loading" data-test="portfolio-refresh" @click="load()">
        Refresh
      </v-btn>
    </div>

    <v-alert v-if="error" type="error" variant="tonal" class="mb-4" data-test="portfolio-error">
      {{ error }}
    </v-alert>

    <template v-if="summary">
      <v-sheet
        class="d-flex flex-wrap ga-4 pa-3 mb-4"
        rounded
        border
        data-test="portfolio-totals"
      >
        <div v-for="stage in STAGES" :key="stage.id" class="stat">
          <div class="text-caption text-medium-emphasis">{{ stage.title }}</div>
          <div class="text-h6" :data-test="`total-stage-${stage.id}`">
            {{ summary.totals.by_stage[stage.id] ?? 0 }}
          </div>
        </div>
        <v-divider vertical />
        <div class="stat">
          <div class="text-caption text-medium-emphasis">Baseline budget</div>
          <div class="text-h6" data-test="total-baseline">{{ summary.totals.baseline_total }}</div>
        </div>
        <div class="stat">
          <div class="text-caption text-medium-emphasis">Spend to date</div>
          <div class="text-h6" data-test="total-spend">{{ summary.totals.spend_to_date }}</div>
        </div>
        <div class="stat">
          <div class="text-caption text-medium-emphasis">Rated red</div>
          <div class="text-h6" data-test="total-red">{{ summary.totals.red }}</div>
        </div>
        <div class="stat">
          <div class="text-caption text-medium-emphasis">Rated amber</div>
          <div class="text-h6" data-test="total-amber">{{ summary.totals.amber }}</div>
        </div>
        <div class="stat">
          <div class="text-caption text-medium-emphasis">High risks open</div>
          <div class="text-h6" data-test="total-high">{{ summary.totals.high_risks }}</div>
        </div>
      </v-sheet>

      <div class="d-flex flex-wrap ga-3 mb-4 align-center">
        <v-select
          :model-value="filters.stage"
          :items="stageChoices"
          label="Stage"
          density="compact"
          hide-details
          class="filter"
          data-test="filter-stage"
          @update:model-value="setFilter('stage', $event)"
        />
        <v-select
          :model-value="filters.sponsor"
          :items="sponsorChoices"
          label="Sponsor"
          density="compact"
          hide-details
          class="filter"
          data-test="filter-sponsor"
          @update:model-value="setFilter('sponsor', $event)"
        />
        <v-select
          :model-value="filters.project_manager"
          :items="managerChoices"
          label="Project manager"
          density="compact"
          hide-details
          class="filter"
          data-test="filter-pm"
          @update:model-value="setFilter('project_manager', $event)"
        />
        <v-select
          :model-value="filters.health"
          :items="HEALTH_CHOICES"
          label="Health"
          density="compact"
          hide-details
          class="filter"
          data-test="filter-health"
          @update:model-value="setFilter('health', $event)"
        />
        <v-switch
          :model-value="filters.needs_attention"
          label="Needs attention"
          density="compact"
          hide-details
          color="primary"
          data-test="filter-attention"
          @update:model-value="setFilter('needs_attention', !!$event)"
        />
        <v-switch
          :model-value="filters.show_stopped"
          label="Show cancelled"
          density="compact"
          hide-details
          color="primary"
          data-test="filter-stopped"
          @update:model-value="setFilter('show_stopped', !!$event)"
        />
      </div>

      <p v-if="!summary.items.length" class="text-medium-emphasis" data-test="portfolio-empty">
        No projects match these filters.
      </p>
      <p
        v-if="summary.total > summary.items.length"
        class="text-body-2 text-medium-emphasis"
        data-test="portfolio-more"
      >
        Showing the first {{ summary.items.length }} of {{ summary.total }} projects.
      </p>

      <section
        v-for="stage in shownStages"
        :key="stage.id"
        class="mb-6"
        :data-test="`stage-${stage.id}`"
      >
        <h2 class="text-h6 mb-2">{{ stage.title }}</h2>
        <v-table density="compact">
          <thead>
            <tr>
              <th>Project</th>
              <th>Health</th>
              <th>Budget</th>
              <th>Schedule</th>
              <th>Risk</th>
              <th>Next gate</th>
              <th>Flags</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in rowsIn(summary, stage.id)"
              :key="row.id"
              :class="{ stopped: row.stopped }"
              :data-test="`row-${row.id}`"
            >
              <td>
                <router-link :to="links.project(row)" class="font-weight-bold" data-test="row-name">
                  {{ row.name }}
                </router-link>
                <div class="text-caption text-medium-emphasis">
                  {{ row.client_name ?? 'Internal' }} · Sponsor {{ row.sponsor }} · Project
                  manager {{ row.project_manager }}
                </div>
                <div class="d-flex flex-wrap ga-1 mt-1">
                  <v-chip
                    v-if="row.simulated"
                    size="x-small"
                    color="secondary"
                    variant="outlined"
                    data-test="row-simulated"
                  >
                    Simulated client
                  </v-chip>
                  <v-chip
                    v-if="row.imported"
                    size="x-small"
                    variant="outlined"
                    data-test="row-imported"
                  >
                    Imported
                  </v-chip>
                  <v-chip v-if="row.stopped" size="x-small" color="grey" data-test="row-stopped">
                    Cancelled
                  </v-chip>
                  <v-chip
                    v-for="reason in row.attention"
                    :key="reason"
                    size="x-small"
                    color="accent"
                    variant="flat"
                    data-test="row-attention"
                  >
                    {{ ATTENTION_WORDS[reason] ?? reason }}
                  </v-chip>
                </div>
              </td>
              <td data-test="row-health">
                <router-link :to="links.reports(row)">
                  <v-chip
                    v-if="row.report_rating"
                    size="small"
                    :color="RATING_COLORS[row.report_rating]"
                    variant="flat"
                  >
                    {{ healthText(row) }}
                  </v-chip>
                  <span v-else>{{ healthText(row) }}</span>
                </router-link>
              </td>
              <td data-test="row-budget">
                <router-link :to="links.delivery(row)">{{ budgetText(row) }}</router-link>
                <div
                  v-if="row.spent_pct !== null"
                  class="bar mt-1"
                  :aria-label="`${row.spent_pct}% of the baseline spent`"
                >
                  <div class="bar-fill" :style="{ width: `${Math.min(100, Number(row.spent_pct))}%` }" />
                </div>
              </td>
              <td data-test="row-schedule">
                <router-link :to="links.delivery(row)">{{ scheduleText(row) }}</router-link>
              </td>
              <td data-test="row-risk">
                <router-link :to="links.risks(row)" class="d-flex flex-wrap ga-1">
                  <v-chip
                    v-for="(count, band) in row.risks"
                    :key="band"
                    size="x-small"
                    :color="bandColor(String(band))"
                    variant="flat"
                    :data-test="`row-risk-${band}`"
                  >
                    {{ band }} {{ count }}
                  </v-chip>
                </router-link>
                <div v-if="row.escalations" class="text-caption" data-test="row-escalations">
                  {{ escalationText(row.escalations) }}
                </div>
              </td>
              <td data-test="row-gate">
                <router-link :to="links.board()">{{ gateText(row) }}</router-link>
                <div
                  v-for="line in row.gate_waiting"
                  :key="`${line.step}-${line.text}`"
                  class="text-caption"
                  :class="line.holder === 'person' ? 'font-weight-bold' : 'font-italic'"
                >
                  {{ line.text }}
                </div>
              </td>
              <td data-test="row-flags">
                <router-link
                  v-for="line in row.flags"
                  :key="`${line.step}-${line.text}`"
                  :to="links.reports(row)"
                  class="d-block text-caption"
                >
                  {{ line.text }}
                </router-link>
                <span v-if="!row.flags.length" class="text-medium-emphasis">None</span>
              </td>
            </tr>
          </tbody>
        </v-table>
      </section>
    </template>
  </v-container>
</template>

<style scoped>
.stat {
  min-width: 110px;
}
.filter {
  min-width: 200px;
  max-width: 260px;
}
.stopped {
  opacity: 0.6;
}
.bar {
  height: 6px;
  width: 120px;
  background: rgba(46, 63, 85, 0.15);
  border-radius: 3px;
  overflow: hidden;
}
.bar-fill {
  height: 100%;
  background: rgb(var(--v-theme-secondary));
}
</style>
