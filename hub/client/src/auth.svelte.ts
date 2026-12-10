import { REQUEST_FAILED, UNKNOWN_ERROR, UNREACHABLE } from './copy.ts'
import type { AuthStatus } from './types'

const timeoutMs = 8000

class AuthState {
  required = $state(false)
  authenticated = $state(false)
  ready = $state(false)
  busy = $state(false)
  offline = $state(false)
  error = $state('')
}

export const auth = new AuthState()

function message(error: unknown) {
  return error instanceof Error ? error.message : UNKNOWN_ERROR
}

async function send<T>(path: string, body?: object): Promise<T> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetch('/api' + path, {
      method: body === undefined ? 'GET' : 'POST',
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: 'same-origin',
      signal: controller.signal,
    })
    const data = await response.json().catch(() => null) as { error?: string } | null
    if (!response.ok || data === null) {
      if (!data?.error) console.error('PianoBox request failed', path, response.status)
      throw new Error(data?.error ?? REQUEST_FAILED)
    }
    return data as T
  } catch (error) {
    if ((error as DOMException)?.name === 'AbortError') throw new Error(UNREACHABLE)
    if (error instanceof TypeError) throw new Error(UNREACHABLE)
    throw error
  } finally {
    clearTimeout(timer)
  }
}

let pending: Promise<void> | undefined

export function initializeAuth() {
  if (pending) return pending
  pending = (async () => {
    auth.error = ''
    auth.ready = false
    try {
      const status = await send<AuthStatus>('/auth/status')
      auth.required = status.required
      auth.authenticated = status.authenticated
      auth.offline = false
    } catch (error) {
      auth.required = false
      auth.authenticated = false
      auth.error = message(error)
      auth.offline = auth.error === UNREACHABLE
    } finally {
      auth.ready = true
    }
  })().finally(() => {
    pending = undefined
  })
  return pending
}

export async function login(pin: string) {
  if (auth.busy) return false
  auth.busy = true
  auth.error = ''
  auth.offline = false
  try {
    await send('/auth/login', { pin })
    auth.required = true
    auth.authenticated = true
    auth.ready = true
    return true
  } catch (error) {
    auth.error = message(error)
    auth.offline = auth.error === UNREACHABLE
    return false
  } finally {
    auth.busy = false
  }
}

export async function logout() {
  auth.busy = true
  try {
    await send('/auth/logout', {})
    auth.authenticated = false
    auth.error = ''
    auth.offline = false
  } finally {
    auth.busy = false
  }
}

export function authExpired() {
  if (!auth.authenticated) return
  auth.required = true
  auth.authenticated = false
  auth.offline = false
  auth.error = 'You’re signed out. Enter the PIN to continue.'
}
