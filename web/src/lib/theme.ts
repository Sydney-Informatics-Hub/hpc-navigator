// Light, dark, or as the system says. Kept in this browser only; never needed to work.

export type Theme = 'system' | 'light' | 'dark'

const KEY = 'hpcnav.theme'

export function savedTheme(): Theme {
  try {
    const t = window.localStorage.getItem(KEY)
    return t === 'light' || t === 'dark' ? t : 'system'
  } catch {
    return 'system'
  }
}

export function applyTheme(theme: Theme): void {
  const root = document.documentElement
  if (theme === 'system') delete root.dataset.theme
  else root.dataset.theme = theme
}

export function saveTheme(theme: Theme): void {
  applyTheme(theme)
  try {
    if (theme === 'system') window.localStorage.removeItem(KEY)
    else window.localStorage.setItem(KEY, theme)
  } catch {
    // private window or blocked storage: the choice lasts until the page is reloaded
  }
}
