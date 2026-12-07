import { defineStore } from 'pinia'

import { type Agent, type AgentList, type AgentStatus, agentApi, isConflict } from '../lib/agents'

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
    // Throws the API's refusal, for the switch dialog to show. On a 409 (someone switched the
    // agent meanwhile) the agent is reloaded first, so the page shows its current mode.
    async switchAgent(name: string, on: boolean, reason: string, expectedMode: AgentStatus) {
      try {
        this.replace((await agentApi.switch(name, on, reason, expectedMode)).agent)
      } catch (err) {
        if (isConflict(err)) await this.reload(name)
        throw err
      }
    },
    async reload(name: string) {
      try {
        this.replace((await agentApi.get(name)).agent)
      } catch {
        // The refusal is what the dialog shows; a failed reload leaves the page as it was.
      }
    },
    replace(found: Agent) {
      if (this.registry) {
        this.registry = {
          ...this.registry,
          agents: this.registry.agents.map((a) => (a.name === found.name ? found : a)),
        }
      }
    },
  },
})
