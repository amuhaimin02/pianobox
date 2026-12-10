import { STATUS_COPY } from './copy.ts'
import type { Status } from './types'

export type StatusTone = 'pending' | 'error'

export interface StatusStrip {
  tone: StatusTone
  text: string
  devices: boolean
  wake?: boolean
}

/**
 * The single source for the top-bar strip. Ready audio needs no strip, so it
 * returns undefined. A lost Hub connection wins over stale audio state, and
 * audio errors keep priority over normal playback.
 */
export function statusStrip(disconnected: boolean, status?: Status): StatusStrip | undefined {
  if (disconnected) {
    return { tone: 'error', text: STATUS_COPY.disconnected, devices: false }
  }
  if (!status) return { tone: 'pending', text: STATUS_COPY.connecting, devices: false }
  if (status.sleeping) {
    return { tone: 'pending', text: STATUS_COPY.sleeping, devices: false, wake: true }
  }
  if (!status.available) {
    return {
      tone: 'error',
      text: status.message || STATUS_COPY.offline,
      devices: true,
    }
  }
  if (status.error) return { tone: 'error', text: status.error, devices: false }
  if (status.busy) {
    return {
      tone: 'pending',
      text: status.waiting ? STATUS_COPY.waiting : STATUS_COPY.preparing,
      devices: false,
    }
  }
  return undefined
}
