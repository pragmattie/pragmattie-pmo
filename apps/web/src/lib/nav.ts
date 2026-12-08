// Menu pages and the action each one needs. Which actions a user has comes from the API
// (`actions` on /auth/me), which holds the only permissions table; this list only says what each
// page is for. A page without a view yet (see the router) is hidden from the menu for everyone,
// and its address leads home.

export interface NavItem {
  name: string
  path: string
  title: string
  // The action the page needs, or a list of actions any one of which will do.
  action: string | string[]
}

// Whether a user who holds the actions `can` says yes to may open a page needing `action`.
export function mayOpen(action: string | string[], can: (action: string) => boolean): boolean {
  return (Array.isArray(action) ? action : [action]).some(can)
}

export const NAV_ITEMS: NavItem[] = [
  // The decisions waiting on the signed-in person; the menu shows a dot while any are waiting.
  { name: 'inbox', path: '/inbox', title: 'Inbox', action: 'project:read' },
  // Every request and project as a card by stage, with what each is waiting on.
  { name: 'board', path: '/board', title: 'Board', action: 'project:read' },
  // Every project's health, budget, schedule, risk and next gate on one page (item 8.1).
  { name: 'portfolio', path: '/portfolio', title: 'Portfolio', action: 'project:read' },
  { name: 'projects', path: '/projects', title: 'Projects', action: 'project:read' },
  { name: 'intake', path: '/intake', title: 'Intake', action: 'project:read' },
  { name: 'risks', path: '/risks', title: 'Risks', action: 'project:read' },
  // Every decision about a request or project, by whom, when and with what outcome (item 8.2).
  // The API limits a sponsor or project manager to their own projects.
  { name: 'decisions', path: '/decisions', title: 'Decisions', action: 'project:read' },
  // What agents run here, what each may do alone, who owns it, what it has done, and (for an
  // admin) its off switch (item 8.3).
  { name: 'agents', path: '/agents', title: 'Agents', action: ['audit:read', 'project:write'] },
  // The audit log, read-only.
  { name: 'audit', path: '/audit', title: 'Audit', action: 'audit:read' },
  // Every feature and the rules it follows, grouped by milestone (item 10.2).
  { name: 'standards', path: '/standards', title: 'Standards', action: 'standards:read' },
]

// The menu item a page belongs to, so a detail page highlights its menu page: a project under
// Projects, a request under Intake.
const PARENTS: Record<string, string> = {
  project: 'projects',
  request: 'intake',
  'proposal-print': 'projects',
  'status-reports': 'projects',
  'status-report-executive': 'projects',
}

export function menuItemFor(routeName: string | null | undefined): string | null {
  if (!routeName) return null
  return PARENTS[routeName] ?? routeName
}
