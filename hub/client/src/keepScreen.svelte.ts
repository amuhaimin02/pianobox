import keepScreenMp4 from './assets/keep-screen.mp4'
import keepScreenWebm from './assets/keep-screen.webm'
import { KEEP_SCREEN_STORAGE_KEY, parseKeepScreen, serializeKeepScreen } from './keepScreen.ts'

const canUseDOM = typeof window !== 'undefined' && typeof document !== 'undefined'

function readPreference(): boolean {
  if (!canUseDOM) return false
  try {
    return parseKeepScreen(window.localStorage.getItem(KEEP_SCREEN_STORAGE_KEY))
  } catch {
    return false
  }
}

class KeepScreenState {
  enabled = $state(readPreference())
  active = $state(false)
}

export const keepScreen = new KeepScreenState()

let sentinel: WakeLockSentinel | null = null
let video: HTMLVideoElement | null = null
let requesting = false
let generation = 0
let initialized = false

function fallbackVideo(): HTMLVideoElement | null {
  if (video) return video
  if (!document.body) return null
  video = document.createElement('video')
  video.loop = true
  video.playsInline = true
  video.preload = 'auto'
  video.setAttribute('aria-hidden', 'true')
  // Near-invisible but in the viewport: browsers pause fully hidden or off-screen video.
  video.style.cssText =
    'position:fixed;right:1px;bottom:1px;width:1px;height:1px;opacity:0.01;pointer-events:none;'
  // The silent track stays unmuted: iOS suppresses auto-lock for playing media with an audio track.
  for (const [src, type] of [
    [keepScreenWebm, 'video/webm'],
    [keepScreenMp4, 'video/mp4'],
  ] as const) {
    const source = document.createElement('source')
    source.src = src
    source.type = type
    video.append(source)
  }
  video.addEventListener('ended', () => {
    if (keepScreen.enabled && !document.hidden) void video?.play().catch(() => {})
  })
  document.body.append(video)
  return video
}

async function acquire() {
  if (!keepScreen.enabled || requesting || keepScreen.active || document.hidden) return
  requesting = true
  const ticket = generation
  try {
    if ('wakeLock' in navigator) {
      try {
        const lock = await navigator.wakeLock.request('screen')
        if (ticket !== generation || !keepScreen.enabled) {
          void lock.release().catch(() => {})
          return
        }
        sentinel = lock
        lock.addEventListener('release', () => {
          if (sentinel === lock) {
            sentinel = null
            keepScreen.active = false
          }
        })
        keepScreen.active = true
        return
      } catch {
        if (ticket !== generation || !keepScreen.enabled) return
      }
    }
    const player = fallbackVideo()
    if (!player) return
    await player.play()
    if (ticket !== generation || !keepScreen.enabled) {
      player.pause()
      return
    }
    keepScreen.active = true
  } catch {
    keepScreen.active = false
  } finally {
    requesting = false
  }
}

function release() {
  generation++
  keepScreen.active = false
  const lock = sentinel
  sentinel = null
  if (lock) void lock.release().catch(() => {})
  video?.pause()
}

export function setKeepScreen(enabled: boolean) {
  initKeepScreen()
  keepScreen.enabled = enabled
  if (canUseDOM) {
    try {
      window.localStorage.setItem(KEEP_SCREEN_STORAGE_KEY, serializeKeepScreen(enabled))
    } catch {
      // The preference still applies for this visit when storage is unavailable.
    }
  }
  if (enabled) void acquire()
  else release()
}

export function initKeepScreen() {
  if (!canUseDOM || initialized) return
  initialized = true
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) release()
    else if (keepScreen.enabled) void acquire()
  })
  window.addEventListener('pageshow', () => {
    if (keepScreen.enabled && !document.hidden) void acquire()
  })
  // Safari grants wake locks only with transient activation, so a tap retries
  // after the lock was released or refused at load or on visibilitychange.
  document.addEventListener('pointerdown', () => {
    if (keepScreen.enabled && !keepScreen.active && !document.hidden) void acquire()
  })
  window.addEventListener('storage', event => {
    if (event.key !== KEEP_SCREEN_STORAGE_KEY) return
    keepScreen.enabled = parseKeepScreen(event.newValue)
    if (keepScreen.enabled) void acquire()
    else release()
  })
  if (keepScreen.enabled) void acquire()
}
