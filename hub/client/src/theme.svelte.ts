export type ThemePreference = 'auto' | 'dark' | 'light'
export type ResolvedTheme = 'dark' | 'light'

const STORAGE_KEY = 'pianobox.theme'
const THEME_COLORS: Record<ResolvedTheme, string> = {
  dark: '#110f0e',
  light: '#faf6ef',
}
const canUseDOM = typeof window !== 'undefined' && typeof document !== 'undefined'

function normalize(value: string | null | undefined): ThemePreference {
  return value === 'dark' || value === 'light' || value === 'auto' ? value : 'auto'
}

function readPreference(): ThemePreference {
  if (!canUseDOM) return 'auto'
  try {
    return normalize(window.localStorage.getItem(STORAGE_KEY))
  } catch {
    return 'auto'
  }
}

const media = canUseDOM ? window.matchMedia('(prefers-color-scheme: light)') : undefined

class ThemeState {
  preference = $state<ThemePreference>('auto')
  system = $state<ResolvedTheme>(media?.matches ? 'light' : 'dark')
  resolved = $derived.by<ResolvedTheme>(() => (
    this.preference === 'auto' ? this.system : this.preference
  ))
}

export const theme = new ThemeState()
let initialized = false

function apply(value: ResolvedTheme) {
  if (!canUseDOM) return
  document.documentElement.dataset.theme = value
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', THEME_COLORS[value])
}

export function initTheme() {
  if (initialized || !canUseDOM) return
  initialized = true
  theme.preference = readPreference()
  media?.addEventListener('change', event => {
    theme.system = event.matches ? 'light' : 'dark'
  })
  window.addEventListener('storage', event => {
    if (event.key === STORAGE_KEY) theme.preference = normalize(event.newValue)
  })
  $effect.root(() => {
    $effect(() => apply(theme.resolved))
  })
}

let themeTransitionTimer: ReturnType<typeof setTimeout> | undefined

export function setTheme(preference: ThemePreference) {
  initTheme()
  theme.preference = preference
  if (canUseDOM && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    // Crossfade colors for this manual switch only (never on first load).
    document.documentElement.classList.add('theme-transition')
    clearTimeout(themeTransitionTimer)
    themeTransitionTimer = setTimeout(() => {
      document.documentElement.classList.remove('theme-transition')
    }, 350)
  }
  if (!canUseDOM) return
  try {
    window.localStorage.setItem(STORAGE_KEY, preference)
  } catch {
    // The theme still applies for this visit when storage is unavailable.
  }
}
