<script setup lang="ts">
import { computed, ref } from 'vue'

import {
  type EthicsSeat,
  type EthicsSubject,
  ethicsApi,
  MIN_OVERRULE_REASON,
  mayAnswer,
  mayOverrule,
  mayReview,
  reviewLabel,
  SIMULATED_ETHICS_LABEL,
  STATUS_TEXT,
} from '../lib/ethics'
import { useAuthStore } from '../stores/auth'

// The ethics review seat on a gate (item 8.4): why the work is high-impact, each review with its
// label ("Simulated ethics review" for the simulated reviewer's, never shown as a person's), each
// objection with its answer or overrule, and the form the signed-in person may use: the review
// (an ethics reviewer, or the sponsor in their place), an answer (the project manager) or an
// overrule with a reason (the sponsor). The API checks every rule again.
const props = defineProps<{ seat: EthicsSeat; subject: EthicsSubject; subjectId: number }>()
const emit = defineEmits<{ changed: [] }>()

const auth = useAuthStore()
const role = computed(() => auth.user?.role)
const error = ref('')
const busy = ref(false)
const points = ref<{ point: string; change: string }[]>([])
const answers = ref<Record<string, { answer: 'changed' | 'stands'; text: string }>>({})
const reasons = ref<Record<string, string>>({})

const canReview = computed(() => mayReview(props.seat, role.value))
const canAnswer = computed(() => mayAnswer(props.seat, role.value))
const canOverrule = computed(() => mayOverrule(props.seat, role.value))

function answerOf(key: string) {
  answers.value[key] ??= { answer: 'changed', text: '' }
  return answers.value[key]
}

async function act(run: () => Promise<unknown>) {
  busy.value = true
  error.value = ''
  try {
    await run()
    points.value = []
    emit('changed')
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}

const review = (withObjections: boolean) =>
  act(() =>
    ethicsApi.review(props.subject, props.subjectId, {
      outcome: withObjections ? 'objections' : 'no_objection',
      objections: withObjections ? points.value : [],
    }),
  )
const answer = (key: string) =>
  act(() => ethicsApi.answer(props.subject, props.subjectId, key, answerOf(key)))
const overrule = (key: string) =>
  act(() => ethicsApi.overrule(props.subject, props.subjectId, key, reasons.value[key] ?? ''))
</script>

<template>
  <section class="mt-4" data-test="ethics-review">
    <div class="d-flex align-center ga-2 mb-1">
      <h3 class="text-subtitle-2">Ethics review</h3>
      <v-chip
        v-if="seat.simulated"
        size="small"
        color="warning"
        variant="outlined"
        data-test="ethics-simulated"
      >
        {{ SIMULATED_ETHICS_LABEL }}
      </v-chip>
      <v-chip size="small" variant="tonal" data-test="ethics-status">
        {{ STATUS_TEXT[seat.status] }}
      </v-chip>
    </div>
    <p class="text-caption text-medium-emphasis" data-test="ethics-detail">{{ seat.detail }}</p>
    <p v-if="seat.triggers.length" class="text-caption" data-test="ethics-triggers">
      High-impact AI work: {{ seat.triggers.join('; ') }}.
    </p>
    <v-alert v-if="error" type="error" variant="tonal" class="my-2" data-test="ethics-error">
      {{ error }}
    </v-alert>

    <div v-for="r in seat.reviews" :key="r.id" class="mt-2" :data-test="`ethics-review-${r.id}`">
      <div class="text-body-2">
        <v-chip
          size="x-small"
          :color="r.simulated ? 'warning' : 'primary'"
          variant="tonal"
          data-test="ethics-review-label"
        >
          {{ reviewLabel(r) }}
        </v-chip>
        {{ r.pass_number === 1 ? 'Review' : 'Re-review' }} by {{ r.actor_name }}:
        {{ r.outcome === 'no_objection' ? 'no objection' : 'objections' }}
      </div>
      <ul class="ml-4">
        <li v-for="o in r.objections" :key="o.key" class="text-body-2" :data-test="`objection-${o.key}`">
          {{ o.point }} <em>Change: {{ o.change }}</em>
          <span v-if="o.answer" class="text-medium-emphasis">
            Answer ({{ o.answer === 'changed' ? 'change made' : 'it stands' }}): {{ o.answer_text }}
          </span>
          <span v-if="o.overrule_reason" class="text-medium-emphasis" data-test="overrule-line">
            Overruled by {{ o.overrule_actor_name ?? 'a person' }} (sponsor): {{ o.overrule_reason }}
          </span>
          <div
            v-if="o.state === 'open' && canAnswer && r.pass_number === 1"
            class="d-flex ga-2 align-center"
            data-test="ethics-answer-form"
          >
            <v-select
              v-model="answerOf(o.key).answer"
              :items="[
                { title: 'A change made', value: 'changed' },
                { title: 'It stands', value: 'stands' },
              ]"
              density="compact"
              hide-details
            />
            <v-text-field v-model="answerOf(o.key).text" label="Answer" density="compact" hide-details />
            <v-btn
              size="small"
              :disabled="!answerOf(o.key).text.trim()"
              :loading="busy"
              data-test="ethics-answer"
              @click="answer(o.key)"
            >
              Answer
            </v-btn>
          </div>
          <div
            v-if="o.state === 'open' && canOverrule && r.pass_number === 2"
            class="d-flex ga-2 align-center"
            data-test="ethics-overrule-form"
          >
            <v-text-field
              v-model="reasons[o.key]"
              label="Reason to overrule"
              :hint="`At least ${MIN_OVERRULE_REASON} characters`"
              density="compact"
            />
            <v-btn
              size="small"
              color="warning"
              :disabled="(reasons[o.key] ?? '').trim().length < MIN_OVERRULE_REASON"
              :loading="busy"
              data-test="ethics-overrule"
              @click="overrule(o.key)"
            >
              Overrule
            </v-btn>
          </div>
        </li>
      </ul>
    </div>

    <div v-if="canReview" class="mt-2" data-test="ethics-review-form">
      <p v-if="role === 'sponsor'" class="text-caption">
        There is no ethics reviewer, so you record the review in their place.
      </p>
      <div v-for="(p, index) in points" :key="index" class="d-flex ga-2">
        <v-text-field v-model="p.point" label="Objection" density="compact" />
        <v-text-field v-model="p.change" label="What to change" density="compact" />
      </div>
      <div class="d-flex ga-2">
        <v-btn size="small" variant="text" @click="points.push({ point: '', change: '' })">
          Add an objection
        </v-btn>
        <v-btn
          size="small"
          color="success"
          :disabled="points.length > 0"
          :loading="busy"
          data-test="ethics-no-objection"
          @click="review(false)"
        >
          No objection
        </v-btn>
        <v-btn
          size="small"
          color="warning"
          :disabled="!points.length || points.some((p) => !p.point.trim() || !p.change.trim())"
          :loading="busy"
          data-test="ethics-objections"
          @click="review(true)"
        >
          Record objections
        </v-btn>
      </div>
    </div>
  </section>
</template>
