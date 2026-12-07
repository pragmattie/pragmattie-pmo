<script setup lang="ts">
import { computed, ref } from 'vue'

import {
  type EthicsSubject,
  type HighImpactProject,
  type HighImpactRequest,
  highImpactApi,
  highImpactReason,
  mayFlag,
} from '../lib/ethics'
import { useAuthStore } from '../stores/auth'

// The "High impact" switch on a request or project (item 9.6), with the reason the flag matters.
// Only a person the API would let change it, while the gate is open, gets the switch; everyone
// else sees the state read-only. A refusal shows the API's own message. The API checks again.
const props = defineProps<{
  subject: EthicsSubject
  subjectId: number
  row: HighImpactRequest | HighImpactProject
}>()
const emit = defineEmits<{ changed: [highImpact: boolean] }>()

const auth = useAuthStore()
const error = ref('')
const busy = ref(false)

const value = computed(() => props.row.high_impact ?? false)
const editable = computed(() => mayFlag(props.subject, props.row, auth.user))
const reason = computed(() => highImpactReason(props.subject))

async function change(next: boolean | null) {
  busy.value = true
  error.value = ''
  try {
    const result = await highImpactApi.set(props.subject, props.subjectId, !!next)
    emit('changed', result.high_impact)
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="mt-2 mb-4" data-test="high-impact">
    <v-switch
      v-if="editable"
      :model-value="value"
      color="secondary"
      label="High impact"
      :loading="busy"
      :disabled="busy"
      hide-details
      data-test="high-impact-switch"
      @update:model-value="change"
    />
    <p v-else class="text-body-2" data-test="high-impact-state">
      <strong>High impact:</strong> {{ value ? 'Yes' : 'No' }}
    </p>
    <p class="text-caption text-medium-emphasis" data-test="high-impact-reason">{{ reason }}</p>
    <v-alert
      v-if="error"
      type="error"
      variant="tonal"
      density="compact"
      class="mt-2"
      data-test="high-impact-error"
    >
      {{ error }}
    </v-alert>
  </section>
</template>
