<script setup lang="ts">
import { computed, onMounted, reactive } from 'vue'

import StandardsLens from '../components/StandardsLens.vue'
import {
  type Agent,
  decisionLink,
  modeText,
  NOT_SET,
  REASON_MIN,
  runWarning,
  STATUS_COLORS,
  STATUS_TEXT,
  words,
} from '../lib/agents'
import { parseUtc } from '../lib/inbox'
import { useAgentsStore } from '../stores/agents'
import { useAuthStore } from '../stores/auth'

// The agent registry (item 8.3): every agent's purpose, owner, model and mode, the steps it may
// take alone and who they go to, and what it has done. An admin can switch an agent off, and on
// again, with a reason; the API refuses anyone else and never turns on an agent the policy
// disables. Limits, models and prompts are changed in the policy files and settings, not here.
const auth = useAuthStore()
const store = useAgentsStore()
const mayToggle = computed(() => auth.can('agent:switch'))
const registry = computed(() => store.registry)
const warning = computed(() => (registry.value ? runWarning(registry.value) : null))

// The open switch form, one per agent: its reason, whether it is saving and any refusal.
const forms = reactive<Record<string, { open: boolean; reason: string; saving: boolean; error: string }>>({})

function form(name: string) {
  if (!forms[name]) forms[name] = { open: false, reason: '', saving: false, error: '' }
  return forms[name]
}

const when = (value: string) => parseUtc(value).toLocaleString()

// The switch turns an agent on again only if this page switched it off.
function switchTarget(agent: Agent): boolean | null {
  if (agent.status === 'on') return false
  if (agent.status === 'switched_off') return true
  return null
}

async function submit(agent: Agent) {
  const target = switchTarget(agent)
  const f = form(agent.name)
  if (target === null || f.reason.trim().length < REASON_MIN) return
  f.saving = true
  try {
    await store.switchAgent(agent.name, target, f.reason.trim(), agent.status)
    f.open = false
    f.reason = ''
    f.error = ''
  } catch (err) {
    f.error = err instanceof Error ? err.message : 'Something went wrong. Please try again.'
  } finally {
    f.saving = false
  }
}

onMounted(() => store.load())
</script>

<template>
  <v-container>
    <div class="d-flex align-center mb-2">
      <h1 class="text-h5">Agents</h1>
      <v-spacer />
      <StandardsLens screen="agents" />
    </div>
    <p class="text-body-2 text-medium-emphasis mb-4">
      What each agent may do alone, who owns it and what it has done. Limits, models and prompts
      are changed in the policy files and settings by a person.
    </p>

    <v-alert v-if="store.error" type="error" variant="tonal" class="mb-4" data-test="agents-error">
      {{ store.error }}
    </v-alert>

    <template v-if="registry">
      <div class="mb-4" data-test="run-modes">
        <v-chip class="mr-2" variant="tonal" data-test="orchestrator-mode">
          Orchestrator: {{ registry.orchestrator_mode }}
        </v-chip>
        <v-chip variant="tonal" data-test="agent-mode">Agents: {{ registry.agent_mode }}</v-chip>
      </div>
      <v-alert v-if="warning" type="warning" variant="tonal" class="mb-4" data-test="run-warning">
        {{ warning }}
      </v-alert>

      <v-card
        v-for="agent in registry.agents"
        :key="agent.name"
        class="mb-4"
        :data-test="`agent-${agent.name}`"
      >
        <v-card-title class="d-flex align-center flex-wrap ga-2">
          {{ words(agent.name) }}
          <v-chip
            size="small"
            :color="STATUS_COLORS[agent.status]"
            variant="tonal"
            :data-test="`status-${agent.name}`"
          >
            {{ STATUS_TEXT[agent.status] }}
          </v-chip>
        </v-card-title>
        <v-card-text>
          <p class="mb-2" :data-test="`purpose-${agent.name}`">{{ agent.purpose ?? NOT_SET }}</p>
          <div class="text-body-2 mb-2">
            Owner:
            <span :data-test="`owner-${agent.name}`">
              {{ agent.owner ? words(agent.owner) : NOT_SET }}
            </span>
            · Model:
            <span :data-test="`model-${agent.name}`">{{ agent.model ?? 'none (follows rules)' }}</span>
          </div>
          <div v-if="agent.switch" class="text-body-2 mb-2" :data-test="`switch-note-${agent.name}`">
            Switched {{ agent.switch.on ? 'on' : 'off' }} by {{ agent.switch.changed_by ?? 'unknown' }}
            on {{ when(agent.switch.changed_at) }}: {{ agent.switch.reason }}
          </div>

          <h3 class="text-subtitle-2 mt-3">What it may do alone</h3>
          <v-table density="compact" :data-test="`limits-${agent.name}`">
            <thead>
              <tr>
                <th>Step</th>
                <th>Mode</th>
                <th>Now</th>
                <th>Goes to</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="limit in agent.limits" :key="limit.step" :data-test="`limit-${agent.name}-${limit.step}`">
                <td>{{ words(limit.step) }}</td>
                <td>{{ modeText(limit) }}</td>
                <td>{{ words(limit.effective_mode) }}</td>
                <td>{{ words(limit.who) }}</td>
              </tr>
            </tbody>
          </v-table>

          <h3 class="text-subtitle-2 mt-3">Run history</h3>
          <v-table density="compact" :data-test="`history-${agent.name}`">
            <thead>
              <tr>
                <th>Last</th>
                <th>Runs</th>
                <th>Failures</th>
                <th>Held by a person</th>
                <th>Tokens (in / out)</th>
                <th>Cost (USD)</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="t in agent.history" :key="t.days">
                <td>{{ t.days }} days</td>
                <td>{{ t.runs }}</td>
                <td>{{ t.failures }}</td>
                <td>{{ t.holds }}</td>
                <td>{{ t.input_tokens }} / {{ t.output_tokens }}</td>
                <td>{{ t.cost_usd }}</td>
              </tr>
            </tbody>
          </v-table>

          <h3 class="text-subtitle-2 mt-3">Last runs</h3>
          <p v-if="!agent.recent_runs.length" class="text-body-2 text-medium-emphasis">No runs yet.</p>
          <v-table v-else density="compact" :data-test="`runs-${agent.name}`">
            <tbody>
              <tr v-for="run in agent.recent_runs" :key="run.id">
                <td>{{ when(run.when) }}</td>
                <td>{{ run.action ? words(run.action) : '' }}</td>
                <td>{{ words(run.subject_type) }} {{ run.subject_id }}</td>
                <td>{{ words(run.status) }}</td>
                <td>
                  <router-link
                    v-if="decisionLink(run)"
                    :to="{ name: 'decisions', query: decisionLink(run)! }"
                    :data-test="`run-link-${run.id}`"
                  >
                    In the decision log
                  </router-link>
                </td>
              </tr>
            </tbody>
          </v-table>

          <template v-if="mayToggle && switchTarget(agent) !== null">
            <v-btn
              v-if="!form(agent.name).open"
              class="mt-3"
              variant="tonal"
              :color="switchTarget(agent) ? 'primary' : 'warning'"
              :data-test="`switch-${agent.name}`"
              @click="form(agent.name).open = true"
            >
              {{ switchTarget(agent) ? 'Switch on' : 'Switch off' }}
            </v-btn>
            <div v-else class="mt-3" :data-test="`switch-form-${agent.name}`">
              <v-textarea
                v-model="form(agent.name).reason"
                label="Reason (at least 10 characters)"
                rows="2"
                auto-grow
                :counter="500"
                :data-test="`switch-reason-${agent.name}`"
              />
              <v-alert v-if="form(agent.name).error" type="error" variant="tonal" class="mb-2">
                {{ form(agent.name).error }}
              </v-alert>
              <v-btn
                :color="switchTarget(agent) ? 'primary' : 'warning'"
                :loading="form(agent.name).saving"
                :disabled="form(agent.name).reason.trim().length < REASON_MIN"
                :data-test="`switch-confirm-${agent.name}`"
                @click="submit(agent)"
              >
                {{ switchTarget(agent) ? 'Switch on' : 'Switch off' }}
              </v-btn>
              <v-btn variant="text" class="ml-2" @click="form(agent.name).open = false">Cancel</v-btn>
            </div>
          </template>
        </v-card-text>
      </v-card>

      <v-card class="mb-4" data-test="person-steps">
        <v-card-title>Always decided by a person</v-card-title>
        <v-card-text>
          <v-chip v-for="step in registry.person_steps" :key="step" class="mr-2 mb-2" size="small">
            {{ words(step) }}
          </v-chip>
        </v-card-text>
      </v-card>
    </template>
    <v-progress-linear v-else-if="store.loading" indeterminate />
  </v-container>
</template>
