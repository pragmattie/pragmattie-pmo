import { defineStore } from 'pinia'

import { fetchStandards, type Standards } from '../lib/standards'

// The standards map, loaded once per session for every screen's Rules panel and the Standards
// page. A failed load can be tried again.
export const useStandardsStore = defineStore('standards', {
  state: () => ({
    standards: null as Standards | null,
    loading: false,
    error: '',
  }),
  actions: {
    async load() {
      if (this.standards || this.loading) return
      this.loading = true
      this.error = ''
      try {
        this.standards = await fetchStandards()
      } catch (error) {
        this.error = (error as Error).message
      } finally {
        this.loading = false
      }
    },
  },
})
