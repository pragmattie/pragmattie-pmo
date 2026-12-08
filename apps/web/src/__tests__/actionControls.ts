// The controls on a page that act on its records (item 9.5): every button and field except those
// that only move around or choose what is shown. A read-only page has none. `navigation` names
// the page's own such controls by `data-test`; one ending in `-` matches as a prefix.
// The Rules button (item 10.2) only opens a read-only panel.
const NAVIGATION = ['logout', 'back', 'standards-lens', 'standards-panel-close']

export function actionControls(navigation: string[] = [], root: ParentNode = document.body): string[] {
  const allowed = [...NAVIGATION, ...navigation]
  const isNavigation = (name: string) =>
    allowed.some((n) => (n.endsWith('-') ? name.startsWith(n) : name === n))
  return Array.from(root.querySelectorAll('button, input, textarea, select'))
    .map((el) => ({ el, name: el.closest('[data-test]')?.getAttribute('data-test') ?? el.tagName }))
    .filter(({ name }) => !isNavigation(name))
    .map(({ el, name }) => `${name}: ${el.textContent?.trim()}`)
}
