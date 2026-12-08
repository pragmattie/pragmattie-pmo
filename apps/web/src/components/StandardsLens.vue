<script setup lang="ts">
import { computed, ref } from 'vue'
import { useDisplay } from 'vuetify'

import { featuresOn, ruleText } from '../lib/standards'
import { useStandardsStore } from '../stores/standards'

// The standards lens (item 10.2): a "Rules" button for a page's header that opens a side panel
// listing the features shown on this screen, the rules each follows and its notes. `screen` is
// the page's route name in docs/standards-map.yaml.
const props = defineProps<{ screen: string }>()

const store = useStandardsStore()
const display = useDisplay()
const open = ref(false)

const features = computed(() =>
  store.standards ? featuresOn(store.standards, props.screen) : [],
)

function show() {
  open.value = true
  store.load()
}
</script>

<template>
  <v-btn
    variant="text"
    class="d-print-none"
    prepend-icon="$info"
    data-test="standards-lens"
    aria-label="Rules this page follows"
    @click="show"
  >
    Rules
  </v-btn>
  <v-navigation-drawer
    v-model="open"
    location="end"
    temporary
    :width="display.xs.value ? display.width.value : 420"
    data-test="standards-panel"
  >
    <div v-if="open" class="pa-4">
      <div class="d-flex align-start mb-2">
        <h2 class="text-h6 flex-grow-1">Rules this page follows</h2>
        <v-btn
          icon="$close"
          variant="text"
          size="small"
          aria-label="Close rules"
          data-test="standards-panel-close"
          @click="open = false"
        />
      </div>
      <v-progress-linear v-if="store.loading" indeterminate class="mb-2" />
      <v-alert v-else-if="store.error" type="error" variant="tonal" data-test="standards-error">
        {{ store.error }}
        <v-btn variant="text" size="small" data-test="standards-retry" @click="store.load()">
          Try again
        </v-btn>
      </v-alert>
      <template v-else-if="store.standards">
        <p v-if="!features.length" class="text-body-2" data-test="standards-none">
          No features are mapped to this page.
        </p>
        <div
          v-for="feature in features"
          :key="feature.id"
          class="mb-4"
          :data-test="`lens-feature-${feature.id}`"
        >
          <h3 class="text-subtitle-1 font-weight-medium">{{ feature.title }}</h3>
          <ul v-if="feature.rules.length" class="ml-4 text-body-2" data-test="lens-rules">
            <li v-for="rule in feature.rules" :key="rule">
              {{ ruleText(store.standards, rule) }}
            </li>
          </ul>
          <p v-else class="text-body-2 text-medium-emphasis">No rule applies.</p>
          <p v-if="feature.notes" class="text-body-2 text-medium-emphasis mt-1">
            {{ feature.notes }}
          </p>
        </div>
        <router-link :to="{ name: 'standards' }" data-test="standards-all">
          Every feature and rule
        </router-link>
      </template>
    </div>
  </v-navigation-drawer>
</template>
