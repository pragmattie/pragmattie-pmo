<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'

import PageTrail from '../components/PageTrail.vue'
import StandardsLens from '../components/StandardsLens.vue'
import { type ProjectDetail, projectApi } from '../lib/projects'
import { ApiError } from '../lib/risks'
import {
  changedSections,
  figureText,
  liveReport,
  MAX_REASON,
  MAX_SECTION,
  type Period,
  type PeriodsPage,
  RATED,
  reportLink,
  type ReportSummary,
  RATING_COLOR,
  RATING_TEXT,
  SECTIONS,
  type SectionName,
  sourceLink,
  sourceText,
  STATUS_TEXT,
  type StatusReport,
  statusReportApi,
  unreviewedSections,
} from '../lib/statusReports'
import { useAuthStore } from '../stores/auth'

// Status reports (item 7.3): a project's periods, and one report: its ratings with the rule that
// set each, its figures each linked to its source record, and its text. A project manager
// (`report:publish`) starts a draft, writes the text, refreshes the figures, publishes, withdraws
// and corrects; everyone else reads published reports. The API enforces all of it and hides
// drafts from other roles. A section the status report agent drafted (item 7.4) shows "Agent
// draft, not reviewed" with Confirm until a person confirms or edits it; publishing waits for
// every one. A project imported from PragMattie Sync's record (item 8.5) is read-only for
// everyone: no actions. Item 11.7: text is saved on purpose with Save edited text, and leaving,
// switching report, Read figures again, Confirm or Publish with unsaved edits asks first; a short
// checklist names the steps to publish.
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const projectId = computed(() => Number(route.params.id))
const reportId = computed(() => (route.query.report ? Number(route.query.report) : null))
const project = ref<ProjectDetail | null>(null)
const imported = computed(() => project.value?.origin === 'imported')
const canWrite = computed(() => !imported.value && auth.can('report:publish'))

const periods = ref<PeriodsPage | null>(null)
const report = ref<StatusReport | null>(null)
const draftText = ref<Partial<Record<SectionName, string>>>({})
const reason = ref('')
const error = ref('')
const errorItems = ref<string[]>([])
const notice = ref('')
const busy = ref(false)

const isDraft = computed(() => report.value?.status === 'draft')
const editable = computed(() => canWrite.value && isDraft.value)

// The sections whose box differs from the saved text, and whether any does.
const edited = computed(() =>
  editable.value && report.value ? changedSections(report.value, draftText.value) : {},
)
const dirty = computed(() => Object.keys(edited.value).length > 0)

// "Save your edits first?": the dialog answers with save, discard or cancel.
type Answer = 'save' | 'discard' | 'cancel'
const asking = ref<((answer: Answer) => void) | null>(null)

function ask(): Promise<Answer> {
  return new Promise((resolve) => {
    asking.value = (answer) => {
      asking.value = null
      resolve(answer)
    }
  })
}

// Put every box back to the saved text.
function discard() {
  draftText.value = Object.fromEntries(
    SECTIONS.map((s) => [s.name, report.value?.sections[s.name] ?? '']),
  ) as Record<SectionName, string>
}

// Settle any unsaved edits first; true when the caller may go on.
async function settled(): Promise<boolean> {
  if (!dirty.value) return true
  const answer = await ask()
  if (answer === 'cancel') return false
  if (answer === 'discard') {
    discard()
    return true
  }
  return await save()
}

// Run an action once unsaved edits are settled; with none it runs at once.
function guard(action: () => unknown) {
  if (!dirty.value) return action()
  return settled().then((ok) => (ok ? action() : undefined))
}

onBeforeRouteLeave(() => (dirty.value ? settled() : true))
onBeforeRouteUpdate(() => (dirty.value ? settled() : true))

// Reloading or closing the tab with unsaved edits gets the browser's own leave warning.
function warnUnload(event: BeforeUnloadEvent) {
  if (!dirty.value) return
  event.preventDefault()
  event.returnValue = ''
}
window.addEventListener('beforeunload', warnUnload)
onBeforeUnmount(() => window.removeEventListener('beforeunload', warnUnload))

function fail(e: unknown) {
  error.value = (e as Error).message
  errorItems.value = e instanceof ApiError ? e.missing : []
}

function clearMessages() {
  error.value = ''
  errorItems.value = []
  notice.value = ''
}

// The sections each report's agent drafted, kept for the visit: an edit makes a section the
// person's, but it still counts as one of the agent's to review.
const agentNames = ref<Record<number, SectionName[]>>({})

function showReport(found: StatusReport | null) {
  report.value = found
  if (found) {
    const seen = new Set(agentNames.value[found.id] ?? [])
    for (const s of SECTIONS) {
      if (found.section_states?.[s.name]?.source === 'agent') seen.add(s.name)
    }
    agentNames.value[found.id] = SECTIONS.map((s) => s.name).filter((n) => seen.has(n))
  }
  reason.value = ''
  discard()
}

async function loadPeriods() {
  periods.value = await statusReportApi.periods(projectId.value)
}

async function loadReport() {
  if (reportId.value === null) return showReport(null)
  let found: StatusReport
  try {
    found = await statusReportApi.get(projectId.value, reportId.value)
  } catch (e) {
    showReport(null)
    fail(e)
    return
  }
  showReport(found)
  // A sponsor reading a published report here opens it as much as on its one-page view (item
  // 7.5), so tell the API, which keeps only the project sponsor's first opening. Best effort.
  if (auth.user?.role === 'sponsor' && found.status === 'published') {
    statusReportApi.opened(projectId.value, found.id).catch(() => undefined)
  }
}

async function load() {
  clearMessages()
  try {
    project.value = await projectApi.get(projectId.value)
    await loadPeriods()
  } catch (e) {
    fail(e)
  }
  await loadReport()
}

watch(projectId, load, { immediate: true })
watch(reportId, () => {
  clearMessages()
  loadReport()
})

function open(id: number) {
  router.push({ query: { report: String(id) } }).catch(() => undefined)
}

// A sponsor lands on a published report's one-page view (item 7.5); everyone else on this page.
function openReport(item: ReportSummary) {
  if (auth.user?.role === 'sponsor' && item.status === 'published') {
    router
      .push(reportLink(projectId.value, item.id, auth.user.role, item.status))
      .catch(() => undefined)
  } else {
    open(item.id)
  }
}

// Run one write; on success show the report it returns and read the periods again. True when it
// worked.
async function write(step: () => Promise<StatusReport>, done: string): Promise<boolean> {
  clearMessages()
  busy.value = true
  try {
    const result = await step()
    await loadPeriods()
    showReport(result)
    if (result.id !== reportId.value) {
      await router.push({ query: { report: String(result.id) } })
    }
    notice.value = done
    return true
  } catch (e) {
    fail(e)
    return false
  } finally {
    busy.value = false
  }
}

function startDraft(period: Period) {
  guard(() => write(() => statusReportApi.create(projectId.value, period.end), 'Draft started.'))
}

function save(): Promise<boolean> {
  const current = report.value!
  const changed = changedSections(current, draftText.value)
  return write(() => statusReportApi.edit(projectId.value, current, changed), 'Text saved.')
}

function confirmSection(section: SectionName) {
  guard(() =>
    write(
      () => statusReportApi.confirm(projectId.value, report.value!, section),
      'Section confirmed.',
    ),
  )
}

const unreviewed = computed(() => (report.value ? unreviewedSections(report.value) : []))

// Steps to publish: 1. every agent section confirmed or edited (an unsaved edit counts here, and
// step 2 asks for it to be saved), 2. nothing unsaved, 3. no flags.
const agentSections = computed(() => (report.value ? agentNames.value[report.value.id] ?? [] : []))
const reviewedCount = computed(
  () =>
    agentSections.value.filter((n) => !unreviewed.value.includes(n) || n in edited.value).length,
)
const steps = computed(() => {
  const flags = report.value?.flags.length ?? 0
  const agent = agentSections.value.length
  return [
    {
      key: 'review',
      name: '1. Review each section',
      count: `${reviewedCount.value} of ${agent} confirmed or edited`,
      done: reviewedCount.value === agent,
    },
    { key: 'save', name: '2. Save your edits', count: '', done: !dirty.value },
    { key: 'flags', name: '3. Clear the flags', count: String(flags), done: flags === 0 },
  ]
})
// Publish stays off while a step other than saving is missing; with only unsaved edits left it
// is on, and asks to save them first.
const missingStep = computed(() => steps.value.find((s) => !s.done && s.key !== 'save') ?? null)

function refresh() {
  guard(() =>
    write(() => statusReportApi.refresh(projectId.value, report.value!), 'Figures read again.'),
  )
}

function publish() {
  guard(() =>
    write(() => statusReportApi.publish(projectId.value, report.value!), 'Report published.'),
  )
}

function withdraw() {
  write(
    () => statusReportApi.withdraw(projectId.value, report.value!, reason.value),
    'Report withdrawn.',
  )
}

function correct() {
  const current = report.value!
  write(
    () =>
      statusReportApi.create(projectId.value, current.period_end, {
        id: current.id,
        reason: reason.value,
      }),
    'Correction started. Publishing it withdraws the report it replaces.',
  )
}

const flagsBySection = computed(() => {
  const found: Record<string, string[]> = {}
  for (const flag of report.value?.flags ?? []) {
    ;(found[flag.section] ??= []).push(flag.text)
  }
  return found
})
</script>

<template>
  <div>
    <PageTrail
      :crumbs="[
        { title: 'Projects', to: { name: 'projects' } },
        { title: project?.name ?? 'Project', to: { name: 'project', params: { id: projectId } } },
        { title: 'Status reports' },
      ]"
    />
    <div class="d-flex align-center mb-2">
      <h1 class="text-h4 text-primary" data-test="page-title">Status reports</h1>
      <v-spacer />
      <StandardsLens screen="status-reports" />
    </div>
    <p class="text-body-2 text-medium-emphasis mb-4">
      Every figure comes from a record and every rating from the reporting policy. A project
      manager writes the text and publishes; the sponsor sees published reports.
    </p>

    <v-alert
      v-if="imported"
      type="info"
      variant="tonal"
      class="mb-4"
      data-test="imported-banner"
    >
      Imported from PragMattie Sync: read-only. No status report can be made, edited or published here.
    </v-alert>
    <v-alert v-if="error" type="warning" variant="tonal" class="mb-4" data-test="error">
      {{ error }}
      <ul v-if="errorItems.length" class="pl-4 mt-1" data-test="error-items">
        <li v-for="item in errorItems" :key="item">{{ item }}</li>
      </ul>
    </v-alert>
    <v-alert v-if="notice" type="success" variant="tonal" class="mb-4" data-test="notice">
      {{ notice }}
    </v-alert>

    <section class="mb-6" data-test="periods">
      <h2 class="text-subtitle-1 mb-2">Periods</h2>
      <v-alert
        v-if="periods && periods.report_period === null"
        type="info"
        variant="tonal"
        data-test="no-period"
      >
        The plan has no reporting period, so there are no reports yet.
      </v-alert>
      <v-alert
        v-else-if="periods && periods.items.length === 0"
        type="info"
        variant="tonal"
        data-test="no-periods"
      >
        Reports start once the project is in delivery.
      </v-alert>
      <v-table v-else-if="periods" density="compact">
        <thead>
          <tr>
            <th>Period</th>
            <th>Due</th>
            <th>Reports</th>
            <th v-if="canWrite"></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="period in periods.items" :key="period.end" data-test="period">
            <td>{{ period.start }} to {{ period.end }}</td>
            <td>{{ period.due_on }}</td>
            <td>
              <span v-if="period.reports.length === 0" class="text-medium-emphasis">None</span>
              <v-chip
                v-for="item in period.reports"
                :key="item.id"
                size="small"
                class="mr-1"
                :color="item.status === 'withdrawn' ? undefined : RATING_COLOR[item.overall]"
                :variant="item.id === reportId ? 'flat' : 'tonal'"
                data-test="period-report"
                @click="guard(() => openReport(item))"
              >
                {{ STATUS_TEXT[item.status] }}, {{ RATING_TEXT[item.overall] }}
              </v-chip>
            </td>
            <td v-if="canWrite">
              <v-btn
                v-if="!liveReport(period) || liveReport(period)!.status === 'withdrawn'"
                size="small"
                variant="outlined"
                :disabled="busy"
                data-test="start-draft"
                @click="startDraft(period)"
              >
                Start draft
              </v-btn>
            </td>
          </tr>
        </tbody>
      </v-table>
    </section>

    <section v-if="report" data-test="report">
      <div class="d-flex flex-wrap align-center ga-2 mb-2">
        <h2 class="text-h6" data-test="report-title">
          {{ report.period_start }} to {{ report.period_end }}
        </h2>
        <v-chip size="small" data-test="report-status">{{ STATUS_TEXT[report.status] }}</v-chip>
        <v-btn
          v-if="report.status === 'published'"
          size="small"
          variant="text"
          :to="{
            name: 'status-report-executive',
            params: { id: String(projectId), reportId: String(report.id) },
          }"
          data-test="executive-link"
        >
          One-page executive view
        </v-btn>
      </div>
      <p class="text-caption text-medium-emphasis mb-2" data-test="report-meta">
        Due {{ report.due_on }}. Figures read {{ new Date(report.figures_at).toLocaleString() }}.
        <span v-if="report.published_by_name">Published by {{ report.published_by_name }}.</span>
      </p>
      <v-alert
        v-if="report.replaces_id"
        type="info"
        variant="tonal"
        class="mb-2"
        data-test="report-replaces"
      >
        Corrects report {{ report.replaces_id }}: {{ report.replace_reason }}
      </v-alert>
      <v-alert
        v-if="report.status === 'withdrawn'"
        type="warning"
        variant="tonal"
        class="mb-2"
        data-test="report-withdrawn"
      >
        Withdrawn: {{ report.withdrawn_reason }}
        <span v-if="report.replaced_by_id">
          Replaced by
          <a href="#" data-test="replaced-by" @click.prevent="open(report.replaced_by_id!)">
            report {{ report.replaced_by_id }}</a
          >.
        </span>
      </v-alert>

      <h3 class="text-subtitle-1 mt-4 mb-2">Ratings</h3>
      <v-table density="compact" data-test="ratings">
        <tbody>
          <tr v-for="item in RATED" :key="item.name" :data-test="`rating-${item.name}`">
            <th scope="row">{{ item.title }}</th>
            <td>
              <v-chip size="small" :color="RATING_COLOR[report.ratings[item.name].rating]">
                {{ RATING_TEXT[report.ratings[item.name].rating] }}
              </v-chip>
            </td>
            <td>
              {{ report.ratings[item.name].text }}
              <div class="text-caption text-medium-emphasis" data-test="rating-rule">
                Rule: {{ report.ratings[item.name].rule }}
              </div>
            </td>
          </tr>
        </tbody>
      </v-table>

      <h3 class="text-subtitle-1 mt-4 mb-2">Figures</h3>
      <v-table density="compact" data-test="figures">
        <tbody>
          <tr v-for="figure in report.figures" :key="figure.key" data-test="figure">
            <th scope="row">{{ figure.label }}</th>
            <td data-test="figure-value">{{ figureText(figure) }}</td>
            <td>
              <div class="text-caption">{{ figure.note }}</div>
              <router-link
                v-for="source in figure.sources"
                :key="`${source.table}-${source.id}-${source.field}`"
                :to="sourceLink(projectId, source)"
                class="text-caption mr-2"
                data-test="figure-source"
              >
                {{ sourceText(source) }}
              </router-link>
            </td>
          </tr>
        </tbody>
      </v-table>

      <section v-if="editable" class="mt-4" data-test="steps">
        <h3 class="text-subtitle-1 mb-1">Steps to publish</h3>
        <ul class="text-body-2 pl-0" style="list-style: none">
          <li
            v-for="step in steps"
            :key="step.key"
            :class="step.done ? 'text-success' : ''"
            :data-test="`step-${step.key}`"
            :data-done="step.done"
          >
            <v-icon size="small" :icon="step.done ? '$success' : '$checkboxOff'" />
            {{ step.name }}<span v-if="step.count"> ({{ step.count }})</span>
          </li>
        </ul>
      </section>

      <h3 class="text-subtitle-1 mt-4 mb-2">Text</h3>
      <div v-for="section in SECTIONS" :key="section.name" class="mb-3">
        <div
          v-if="report.section_states?.[section.name]?.unreviewed || section.name in edited"
          class="d-flex align-center ga-2 mb-1"
        >
          <v-chip
            v-if="report.section_states?.[section.name]?.unreviewed"
            size="small"
            color="warning"
            variant="tonal"
            :data-test="`agent-chip-${section.name}`"
          >
            Agent draft, not reviewed
          </v-chip>
          <v-btn
            v-if="editable && report.section_states?.[section.name]?.unreviewed"
            size="small"
            variant="text"
            :disabled="busy"
            :data-test="`confirm-${section.name}`"
            @click="confirmSection(section.name)"
          >
            Confirm
          </v-btn>
          <v-chip
            v-if="section.name in edited"
            size="small"
            color="info"
            variant="tonal"
            :data-test="`edited-${section.name}`"
          >
            Edited, not saved
          </v-chip>
        </div>
        <template v-if="editable">
          <v-textarea
            v-model="draftText[section.name]"
            :label="section.title"
            :counter="MAX_SECTION"
            :maxlength="MAX_SECTION"
            rows="2"
            auto-grow
            hide-details="auto"
            :data-test="`section-input-${section.name}`"
          />
        </template>
        <template v-else>
          <h4 class="text-body-2 font-weight-bold">{{ section.title }}</h4>
          <p class="pre text-body-2" :data-test="`section-${section.name}`">
            {{ report.sections[section.name] || 'Nothing written.' }}
          </p>
        </template>
        <ul
          v-if="flagsBySection[section.name]"
          class="pl-4 text-caption text-warning"
          :data-test="`flags-${section.name}`"
        >
          <li v-for="text in flagsBySection[section.name]" :key="text">
            {{ text }} isn't one of the report's figures
          </li>
        </ul>
      </div>

      <div v-if="canWrite && report.status !== 'withdrawn'" class="mt-4" data-test="actions">
        <div v-if="editable" class="d-flex flex-wrap ga-2 mb-3">
          <v-btn v-if="dirty" color="primary" :disabled="busy" data-test="save" @click="save">
            Save edited text
          </v-btn>
          <v-btn variant="outlined" :disabled="busy" data-test="refresh" @click="refresh">
            Read figures again
          </v-btn>
          <v-btn
            color="secondary"
            :disabled="busy || missingStep !== null"
            data-test="publish"
            @click="publish"
          >
            Publish
          </v-btn>
        </div>
        <p v-if="editable && missingStep" class="text-caption mb-3" data-test="publish-hint">
          Publish needs: step {{ missingStep.name }}
        </p>
        <p v-else-if="editable && dirty" class="text-caption mb-3" data-test="publish-hint">
          Publish asks to save your edits first.
        </p>
        <v-text-field
          v-model="reason"
          :label="isDraft ? 'Reason to withdraw' : 'Reason for a correction or withdrawal'"
          :maxlength="MAX_REASON"
          density="compact"
          hide-details="auto"
          class="mb-2"
          data-test="reason"
        />
        <div class="d-flex flex-wrap ga-2">
          <v-btn
            v-if="!isDraft"
            variant="outlined"
            :disabled="busy || !reason.trim()"
            data-test="correct"
            @click="correct"
          >
            Start a correction
          </v-btn>
          <v-btn
            color="error"
            variant="outlined"
            :disabled="busy || !reason.trim()"
            data-test="withdraw"
            @click="withdraw"
          >
            Withdraw
          </v-btn>
        </div>
      </div>
    </section>

    <!-- Mounted only while asking: an open overlay holds navigation back by a tick. -->
    <v-dialog
      v-if="asking"
      :model-value="true"
      max-width="480"
      @update:model-value="asking?.('cancel')"
    >
      <v-card data-test="unsaved-dialog">
        <v-card-title>Save your edits first?</v-card-title>
        <v-card-text>Some sections have text that isn't saved yet.</v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" data-test="unsaved-cancel" @click="asking?.('cancel')">Cancel</v-btn>
          <v-btn variant="text" data-test="unsaved-discard" @click="asking?.('discard')">
            Discard
          </v-btn>
          <v-btn color="primary" variant="flat" data-test="unsaved-save" @click="asking?.('save')">
            Save
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>
