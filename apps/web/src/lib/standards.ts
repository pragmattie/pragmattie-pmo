// The standards map (item 10.2): which of our own rules each feature follows and the screens it
// shows up on, from GET /api/v1/standards (docs/standards-map.yaml). Read-only: the web never
// edits the map. Rule titles come from policies/project-rules.md; when the API can't read that
// file a rule has its id only.

import { apiFetch } from './api'

export interface Rule {
  id: string
  title: string | null
}

export interface Feature {
  id: string
  title: string
  rules: string[]
  notes: string
  // Route names of the screens the feature shows up on.
  screens: string[]
}

export interface Standards {
  version: number
  // Route name to the title the Standards page links it by.
  screens: Record<string, string>
  rules: Rule[]
  features: Feature[]
}

export async function fetchStandards(): Promise<Standards> {
  const response = await apiFetch('/api/v1/standards')
  if (!response.ok) throw new Error('The rules could not be loaded. Try again.')
  return (await response.json()) as Standards
}

// The milestone a feature belongs to: the "P<n>" its id starts with.
export function milestoneOf(feature: Feature): string {
  return feature.id.split('-', 1)[0]
}

// The features shown on one screen, in map order.
export function featuresOn(standards: Standards, screen: string): Feature[] {
  return standards.features.filter((feature) => feature.screens.includes(screen))
}

// Features grouped by milestone, in milestone order (P1, P2, ... P10), keeping map order inside
// each; with `rule`, only the features that follow it.
export function byMilestone(
  features: Feature[],
  rule: string | null = null,
): { milestone: string; features: Feature[] }[] {
  const groups = new Map<string, Feature[]>()
  for (const feature of features) {
    if (rule && !feature.rules.includes(rule)) continue
    const milestone = milestoneOf(feature)
    groups.set(milestone, [...(groups.get(milestone) ?? []), feature])
  }
  return [...groups.entries()]
    .sort(([a], [b]) => Number(a.slice(1)) - Number(b.slice(1)))
    .map(([milestone, list]) => ({ milestone, features: list }))
}

// "R1: Agent output is a proposal." or, without a title, just "R1".
export function ruleText(standards: Standards, id: string): string {
  const title = standards.rules.find((rule) => rule.id === id)?.title
  return title ? `${id}: ${title}` : id
}
