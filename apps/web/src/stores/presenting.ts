import { defineStore } from 'pinia'

// Whether a page is being presented full screen (item 10.3): while on, the app hides its header,
// menu and footer. The offer page turns it on with Present and off with Escape or on leaving.
export const usePresentingStore = defineStore('presenting', {
  state: () => ({ on: false }),
})
