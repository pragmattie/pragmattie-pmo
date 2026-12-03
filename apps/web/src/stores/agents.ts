import { defineStore } from 'pinia'

import { type AgentList, agentApi } from '../lib/agents'

// The agent registry as last loaded, so a switch updates the page in place.
export const useAgentsStore = defineStore('agents', {
  state: () => ({
    registry: null as AgentList | null,
    loading: false,
    error: '',
  }),
  actions: {
    async load() {
      this.loading = true
      try {
        this.registry = await agentApi.list()
        this.error = ''
      } catch (err) {
        this.error = err instanceof Error ? err.message : 'Something went wrong. Please try again.'
      } finally {
        this.loading = false
      }
    },
    // Throws the API's refusal, for the switch dialog to show.
    async switchAgent(name: string, on: boolean, reason: string) {
      const found = await agentApi.switch(name, on, reason)
      if (this.registry) {
        this.registry = {
          ...this.registry,
          agents: this.registry.agents.map((a) => (a.name === name ? found.agent : a)),
        }
      }
    },
  },
})
