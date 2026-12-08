<script setup lang="ts">
import { onMounted, onUnmounted } from 'vue'

import StandardsLens from '../components/StandardsLens.vue'
import offer from '../content/offer.json'
import { usePresentingStore } from '../stores/presenting'

// PragMattie Growth Partners' consulting offer as one full-screen slide (item 10.3). Every word
// comes from content/offer.json, so the text changes without touching this component.
const presenting = usePresentingStore()

const MAX_OFFERS = 4
const offers = offer.offers.slice(0, MAX_OFFERS)

function onKey(event: KeyboardEvent) {
  if (event.key === 'Escape' && presenting.on) presenting.on = false
}

onMounted(() => window.addEventListener('keydown', onKey))
onUnmounted(() => {
  window.removeEventListener('keydown', onKey)
  presenting.on = false
})
</script>

<template>
  <div class="offer-page" :class="{ presenting: presenting.on }" data-test="offer-page">
    <div v-if="!presenting.on" class="offer-tools d-print-none">
      <StandardsLens screen="offer" />
      <v-btn color="secondary" variant="flat" data-test="offer-present" @click="presenting.on = true">
        Present
      </v-btn>
    </div>
    <section class="offer-slide">
      <h1 class="offer-headline text-primary" data-test="offer-headline">{{ offer.headline }}</h1>
      <div class="offer-grid">
        <v-card
          v-for="(item, index) in offers"
          :key="item.title"
          variant="outlined"
          class="offer-card"
          :data-test="`offer-${index}`"
        >
          <v-card-title class="text-secondary text-wrap" data-test="offer-title">
            {{ item.title }}
          </v-card-title>
          <v-card-text class="text-body-1" data-test="offer-text">{{ item.text }}</v-card-text>
        </v-card>
      </div>
      <p class="offer-how text-h6" data-test="offer-how">{{ offer.howWeWork }}</p>
      <p class="offer-contact text-body-1" data-test="offer-contact">
        {{ offer.contact.name }}, {{ offer.contact.role }}, {{ offer.contact.company }},
        <a :href="`mailto:${offer.contact.email}`" data-test="offer-email">{{
          offer.contact.email
        }}</a>
      </p>
    </section>
  </div>
</template>

<style scoped>
.offer-page {
  position: relative;
  display: flex;
  min-height: 100%;
}
.offer-page.presenting {
  min-height: 100vh;
}
.offer-tools {
  position: absolute;
  top: 16px;
  right: 16px;
  display: flex;
  gap: 8px;
}
.offer-slide {
  flex: 1;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 32px;
  padding: 48px 6vw;
  border-top: 8px solid rgb(var(--v-theme-accent));
}
.offer-headline {
  font-size: clamp(2rem, 4vw, 3.5rem);
  line-height: 1.15;
  font-weight: 600;
}
.offer-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 24px;
}
.offer-card {
  border-color: rgb(var(--v-theme-secondary));
}
.offer-how {
  font-style: italic;
  border-left: 4px solid rgb(var(--v-theme-accent));
  padding-left: 16px;
}
.offer-contact a {
  color: rgb(var(--v-theme-secondary));
}

/* One landscape page: no app chrome, the slide fills the sheet. `scoped` doesn't reach @page, so
   the landscape sheet is a named page used only by .offer-page; other pages keep their own. */
@media print {
  @page offer {
    size: landscape;
    margin: 12mm;
  }
  .offer-page {
    page: offer;
  }
  .offer-page,
  .offer-page.presenting {
    min-height: auto;
  }
  .offer-slide {
    padding: 0;
    gap: 18px;
    break-inside: avoid;
  }
  .offer-headline {
    font-size: 28pt;
  }
  .offer-grid {
    grid-template-columns: none;
    grid-auto-flow: column;
    grid-auto-columns: 1fr;
    gap: 12px;
  }
}
</style>
