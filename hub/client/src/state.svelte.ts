import { untrack } from 'svelte'
import { authExpired } from './auth.svelte.ts'
import { REQUEST_FAILED, UNKNOWN_ERROR, UNREACHABLE } from './copy.ts'
import type { HeldKey, Status } from './types'

export async function request<T = unknown>(path: string, options: RequestInit = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch('/api' + path, options)
  } catch (error) {
    if ((error as DOMException)?.name === 'AbortError') throw error
    throw new Error(UNREACHABLE)
  }
  if (response.status === 401) authExpired()
  const data = await response.json().catch(error => {
    if ((error as DOMException)?.name === 'AbortError') throw error
    return null
  })
  if (!response.ok || data === null) {
    if (!data?.error) console.error('PianoBox request failed', path, response.status)
    throw new Error(data?.error ?? REQUEST_FAILED)
  }
  return data as T
}

export function write<T = unknown>(path: string, body: object = {}, method = 'POST') {
  return request<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: method === 'DELETE' ? undefined : JSON.stringify(body),
  })
}

class HubState {
  status = $state.raw<Status>()
  statusAt = $state(performance.now())
  liveKeys = $state.raw<HeldKey[]>([])
  disconnected = $state(false)
  notice = $state<{ text: string; error: boolean; seq: number }>()
  revision = $state(0)
  importRevision = $state(0)
  revisions = $state<Record<string, number>>({})
}

export const hub = new HubState()
const noticeDuration = 5500
const errorNoticeDuration = 8000
let noticeTimer: ReturnType<typeof setTimeout> | undefined
let noticeSeq = 0
let lastNotice = ''
let lastNoticeAt = 0
let statusVersion = 0
let revisionProtocol = false

export function inform(text: string, error = false) {
  // The status strip already reports a lost Hub connection; a toast would repeat it.
  if (text === UNREACHABLE) return
  const now = Date.now()
  const key = (error ? 'error:' : 'info:') + text
  const duration = error ? errorNoticeDuration : noticeDuration
  // Several resources can fail together while a page opens. Show one toast for
  // the same message instead of restarting it for each watcher.
  if (key === lastNotice && now - lastNoticeAt < 1500) {
    clearTimeout(noticeTimer)
    lastNoticeAt = now
    noticeTimer = setTimeout(() => { hub.notice = undefined }, duration)
    return
  }
  lastNotice = key
  lastNoticeAt = now
  hub.notice = { text, error, seq: ++noticeSeq }
  clearTimeout(noticeTimer)
  noticeTimer = setTimeout(() => { hub.notice = undefined }, duration)
}

export function problem(error: unknown) {
  inform(error instanceof Error ? error.message : UNKNOWN_ERROR, true)
}

export function watchError(source: () => string | undefined) {
  $effect(() => {
    const message = source()
    if (message) inform(message, true)
  })
}

function updateRevisions(revisions: Record<string, number>) {
  revisionProtocol = true
  for (const [scope, revision] of Object.entries(revisions)) hub.revisions[scope] = revision
}

function updateStatus(value: Status, at = performance.now()) {
  statusVersion++
  if (value.revisions) updateRevisions(value.revisions)
  hub.status = value
  // Keep the arrival time with the status so playheads can advance from when
  // the sample was taken instead of when the effect happens to run.
  hub.statusAt = at
  hub.disconnected = false
  if (value.general?.keyboard === false && value.general?.chords === false
      && hub.liveKeys.length) hub.liveKeys = []
}

/** Time (performance.now clock) at which the current status was observed. */
export function statusSampledAt() {
  return hub.statusAt - (hub.status?.engine_age ?? 0) * 1000
}

export async function refreshStatus(signal?: AbortSignal, polling = false) {
  const version = statusVersion
  try {
    const value = await request<Status>(polling ? '/status?poll=1' : '/status', { signal })
    if (version === statusVersion && !signal?.aborted) updateStatus(value)
  } catch {
    if (version === statusVersion && !signal?.aborted) hub.disconnected = true
  }
}

export async function wakeAudio() {
  const result = await request<{ awake: boolean }>('/audio/wake', { method: 'POST' })
  if (!result.awake) throw new Error('Audio could not wake. Check the output in Settings.')
}

export function invalidate() {
  hub.revision++
}

export function invalidateImports() {
  hub.importRevision++
}

function resync() {
  invalidate()
  invalidateImports()
}

export function useLiveConnection(wantsKeys: () => boolean) {
  let stream: EventSource | undefined
  let retry: ReturnType<typeof setTimeout> | undefined
  let poll: ReturnType<typeof setInterval> | undefined
  let heartbeat: ReturnType<typeof setTimeout> | undefined
  let controller: AbortController | undefined

  function close() {
    stream?.close()
    stream = undefined
    hub.liveKeys = []
    clearTimeout(retry)
    clearTimeout(heartbeat)
    clearInterval(poll)
    retry = undefined
    heartbeat = undefined
    poll = undefined
    controller?.abort()
  }

  function read() {
    controller?.abort()
    controller = new AbortController()
    void refreshStatus(controller.signal, true)
  }

  function fallback() {
    if (document.hidden) return
    if (poll === undefined) {
      read()
      poll = setInterval(read, 1500)
    }
  }

  function connect() {
    if (document.hidden) return
    const source = new EventSource('/api/events?keys=' + (wantsKeys() ? '1' : '0'))
    stream = source
    function lost() {
      if (stream !== source) return
      source.close()
      stream = undefined
      hub.liveKeys = []
      clearTimeout(heartbeat)
      fallback()
      retry = setTimeout(connect, 4000)
    }
    function received() {
      clearTimeout(heartbeat)
      heartbeat = setTimeout(lost, 32000)
    }
    received()
    source.onopen = () => {
      if (stream !== source) return
      clearInterval(poll)
      poll = undefined
      if (!revisionProtocol) resync()
      received()
    }
    source.onerror = lost
    source.addEventListener('status', (event: MessageEvent<string>) => {
      if (stream !== source) return
      const now = performance.now()
      const at = event.timeStamp > 0 && event.timeStamp <= now + 1 ? event.timeStamp : now
      updateStatus(JSON.parse(event.data) as Status, at)
      received()
    })
    source.addEventListener('keys', (event: MessageEvent<string>) => {
      if (stream !== source) return
      try {
        const payload = JSON.parse(event.data) as { keys?: HeldKey[] }
        hub.liveKeys = Array.isArray(payload.keys)
          ? payload.keys.filter(note => Number.isInteger(note?.key) && note.key >= 0
              && note.key <= 127 && Number.isInteger(note?.velocity)
              && note.velocity >= 1 && note.velocity <= 127)
          : []
      } catch {
        hub.liveKeys = []
      }
      received()
    })
    source.addEventListener('changed', (event: MessageEvent<string>) => {
      if (stream !== source) return
      const { scopes, revisions } = JSON.parse(event.data) as {
        scopes?: string[]; revisions?: Record<string, number>
      }
      if (revisions) updateRevisions(revisions)
      else {
        if (!scopes || scopes.includes('resources')) invalidate()
        if (!scopes || scopes.includes('imports')) invalidateImports()
      }
      received()
    })
    source.addEventListener('heartbeat', received)
  }

  function visibility() {
    close()
    if (!document.hidden) {
      fallback()
      connect()
    }
  }

  $effect(() => {
    wantsKeys()
    document.addEventListener('visibilitychange', visibility)
    window.addEventListener('pageshow', visibility)
    untrack(visibility)
    return () => {
      document.removeEventListener('visibilitychange', visibility)
      window.removeEventListener('pageshow', visibility)
      close()
    }
  })
}

class ResourceEntry<T> {
  data = $state.raw<T>()
  error = $state('')
  loading = $state(false)
  subscribers = 0
  queued = false
  pending: Promise<void> | undefined
  readonly path: string

  constructor(path: string) {
    this.path = path
  }

  refresh() {
    if (!this.path) return Promise.resolve()
    this.queued = true
    if (this.pending) return this.pending
    const pending = (async () => {
      this.loading = true
      try {
        while (this.queued) {
          this.queued = false
          try {
            this.data = await request<T>(this.path)
            this.error = ''
          } catch (failure) {
            this.error = (failure as Error).message
          }
        }
      } finally {
        this.loading = false
        this.pending = undefined
      }
    })()
    this.pending = pending
    return pending
  }
}

// Keep fetched resources across route changes so views render cached data first.
const resources = new Map<string, ResourceEntry<unknown>>()
const resourceLimit = 64

function trimResources() {
  for (const [path, entry] of resources) {
    if (resources.size <= resourceLimit) break
    if (!entry.subscribers) resources.delete(path)
  }
}

function resource<T>(path: string): ResourceEntry<T> {
  const entry = resources.get(path) ?? new ResourceEntry<T>(path)
  resources.delete(path)
  resources.set(path, entry)
  return entry as ResourceEntry<T>
}

function resourceScope(path: string) {
  if (path.startsWith('/live/')) return 'summary'
  if (path.startsWith('/settings/')) {
    const page = path.split('/')[2]
    return page === 'performance' ? 'devices' : page
  }
  if (/^\/recordings\/.+\/peaks(?:\?|$)/.test(path) || path.endsWith('/entries')) return undefined
  return path.split(/[/?]/)[1] || undefined
}

export interface Resource<T> {
  readonly data: T | undefined
  readonly error: string
  readonly loading: boolean
  refresh: () => Promise<void>
}

export function createResource<T>(path: string | (() => string), interval?: number): Resource<T> {
  const currentPath = typeof path === 'function' ? path : () => path
  const entry = $derived(resource<T>(currentPath()))

  $effect(() => {
    const active = entry
    active.subscribers++
    trimResources()
    return () => { active.subscribers-- }
  })

  $effect(() => {
    const active = entry
    if (!active.path) return
    const scope = resourceScope(active.path)
    if (scope) {
      hub.revisions[scope === 'jobs' ? 'imports' : scope]
      if (scope === 'jobs') hub.importRevision
      else hub.revision
    }
    const timer = setTimeout(() => void active.refresh(), untrack(() => active.data === undefined ? 0 : 100))
    return () => clearTimeout(timer)
  })

  $effect(() => {
    if (!interval) return
    const active = entry
    const timer = setInterval(() => {
      if (!document.hidden) void active.refresh()
    }, interval)
    return () => clearInterval(timer)
  })

  return {
    get data() { return entry.data },
    get error() { return entry.error },
    get loading() { return entry.loading },
    refresh: () => entry.refresh(),
  }
}

export async function command(path: string, body?: object) {
  try {
    await write(path, body)
    invalidate()
    await refreshStatus()
  } catch (error) {
    problem(error)
  }
}
