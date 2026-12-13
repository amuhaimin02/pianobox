import type { Component } from 'svelte'
import { tick } from 'svelte'
import Home from './views/Home.svelte'
import {
  matchRoute, normalizePath, parseQuery, type HubRoute, type RouteName,
} from './routes'

class RouterState {
  path = $state(normalizePath(location.pathname))
  query = $state<Record<string, string | string[]>>(parseQuery(location.search))
  name = $state<HubRoute['name']>('Home')
  heading = $state('')
  title = $state('PianoBox')
  view = $state.raw<Component>()
  loading = $state(false)
  error = $state('')
  // Increments on every change of route name so App can key (and enter-animate)
  // the incoming page. Query-only changes keep the key, so the page does not
  // remount. Stays 0 for the initial page, which mounts without animation.
  navKey = $state(0)
}

export const router = new RouterState()

const loaders: Record<RouteName, () => Promise<{ default: Component }>> = {
  Home: () => Promise.resolve({ default: Home }),
  Setup: () => import('./views/Setup.svelte'),
  Live: () => import('./views/Live.svelte'),
  Tracks: () => import('./views/Tracks.svelte'),
  Recordings: () => import('./views/Recordings.svelte'),
  Metronome: () => import('./views/Metronome.svelte'),
  Bluetooth: () => import('./views/Bluetooth.svelte'),
  Practice: () => import('./views/Practice.svelte'),
  Settings: () => import('./views/Settings.svelte'),
  Devices: () => import('./views/Devices.svelte'),
  Controls: () => import('./views/Controls.svelte'),
  General: () => import('./views/General.svelte'),
  Calibration: () => import('./views/Calibration.svelte'),
  System: () => import('./views/System.svelte'),
}
const loaded = new Map<HubRoute['name'], Component>([[ 'Home', Home ]])
const home = matchRoute('/')!
let navigation = 0

interface ScrollPosition {
  left: number
  top: number
}

// Keep one saved position per history entry so back/forward restores the page
// where the user left it.
const SCROLL_KEY = 'pianobox.scroll'
const positions = new Map<string, ScrollPosition>()
let scrollKey = ''
let scrollFrame = 0
let keySeed = 0

function historyState(): Record<string, unknown> {
  const value = history.state
  return value && typeof value === 'object' ? value as Record<string, unknown> : {}
}

function storedScrollKey(): string {
  const value = historyState()[SCROLL_KEY]
  return typeof value === 'string' ? value : ''
}

function createScrollKey(): string {
  keySeed += 1
  return Date.now().toString(36) + '-' + keySeed.toString(36)
}

function ensureEntryKey(): string {
  const existing = storedScrollKey()
  if (existing) return existing
  const key = createScrollKey()
  history.replaceState({ ...historyState(), [SCROLL_KEY]: key }, '')
  return key
}

function rememberScroll() {
  if (!scrollKey) return
  positions.set(scrollKey, { left: window.scrollX, top: window.scrollY })
}

function scheduleRemember() {
  if (scrollFrame) return
  scrollFrame = requestAnimationFrame(() => {
    scrollFrame = 0
    rememberScroll()
  })
}

function installEntry(url: URL, replace: boolean) {
  rememberScroll()
  const key = createScrollKey()
  const state = { ...historyState(), [SCROLL_KEY]: key }
  const target = url.pathname + url.search + url.hash
  if (replace) history.replaceState(state, '', target)
  else history.pushState(state, '', target)
  scrollKey = key
}

function scrollTo(url: URL) {
  if (url.hash) {
    try {
      const target = document.querySelector<HTMLElement>(url.hash)
      if (target) {
        target.scrollIntoView()
        return
      }
    } catch {
      // Ignore malformed fragments and fall back to the top.
    }
  }
  window.scrollTo(0, 0)
}

function restoreScroll(key: string, url: URL) {
  const saved = positions.get(key)
  positions.delete(key)
  scrollKey = key
  if (saved) {
    window.scrollTo(saved.left, saved.top)
    return
  }
  scrollTo(url)
}

function apply(route: HubRoute, url: URL) {
  router.path = normalizePath(url.pathname)
  router.query = parseQuery(url.search)
  router.name = route.name
  router.heading = route.name === 'Home' ? '' : route.title
  router.title = route.name === 'Home' ? 'PianoBox' : route.title + ' · PianoBox'
}

async function load(route: HubRoute): Promise<Component> {
  const cached = loaded.get(route.name)
  if (cached) return cached
  const module = await loaders[route.name]()
  loaded.set(route.name, module.default)
  return module.default
}

async function show(
  route: HubRoute, url: URL, mode: 'push' | 'replace' | 'pop', key = '',
) {
  const token = ++navigation
  router.error = ''
  const same = route.name === router.name
  // Keep the page in place when only its query changes (Live tabs), unless the
  // URL points at a fragment that needs scrolling into view.
  const keepScroll = normalizePath(url.pathname) === router.path
    && url.search !== location.search && !url.hash
  if (!same) {
    router.loading = true
    try {
      const Component = await load(route)
      if (token !== navigation) return
      router.navKey++
      router.view = Component
    } catch (error) {
      if (token !== navigation) return
      router.error = error instanceof Error ? error.message : 'This page couldn’t load. Try again.'
      router.loading = false
      return
    }
    router.loading = false
  }
  if (mode !== 'pop') installEntry(url, mode === 'replace')
  apply(route, url)
  await tick()
  if (token !== navigation) return
  if (mode === 'pop') restoreScroll(key, url)
  else if (!keepScroll) scrollTo(url)
}

export async function navigate(to: string, options: { replace?: boolean } = {}) {
  const url = new URL(to, location.href)
  if (url.origin !== location.origin) {
    location.assign(url.href)
    return
  }
  const route = matchRoute(url.pathname) ?? home
  await show(route, url, options.replace ? 'replace' : 'push')
}

export function link(node: HTMLAnchorElement, options: { replace?: boolean } = {}) {
  let settings = options
  function click(event: MouseEvent) {
    if (event.defaultPrevented || event.button !== 0) return
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    if (node.target && node.target !== '_self') return
    if (node.hasAttribute('download') || node.getAttribute('rel') === 'external') return
    const url = new URL(node.href, location.href)
    if (url.origin !== location.origin || url.pathname.startsWith('/api')) return
    if (url.pathname === location.pathname && url.search === location.search && url.hash) return
    event.preventDefault()
    void navigate(url.pathname + url.search + url.hash, { replace: settings?.replace })
  }
  node.addEventListener('click', click)
  return {
    update(next: { replace?: boolean } = {}) { settings = next },
    destroy() { node.removeEventListener('click', click) },
  }
}

if ('scrollRestoration' in history) history.scrollRestoration = 'manual'
window.addEventListener('scroll', scheduleRemember, { passive: true })
scrollKey = ensureEntryKey()

const initial = matchRoute(location.pathname) ?? home
const initialUrl = new URL(location.href)
apply(initial, initialUrl)
if (initial.name === 'Home') {
  router.view = Home
  void tick().then(() => scrollTo(initialUrl))
} else {
  router.loading = true
  void load(initial).then(async Component => {
    if (router.name === initial.name) {
      router.view = Component
      router.loading = false
      await tick()
      scrollTo(initialUrl)
    }
  }).catch(error => {
    router.error = error instanceof Error ? error.message : 'This page couldn’t load. Try again.'
    router.loading = false
  })
}

window.addEventListener('popstate', () => {
  const url = new URL(location.href)
  const route = matchRoute(url.pathname) ?? home
  const key = ensureEntryKey()
  rememberScroll()
  void show(route, url, 'pop', key)
})
