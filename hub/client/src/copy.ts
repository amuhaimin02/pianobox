/** Shared user-facing copy for states that appear on more than one screen. */

import { size, transferProgress } from './format.ts'
import type { Job } from './types'

export const UNREACHABLE =
  'Can’t reach the Hub. Check your network connection, then try again.'
export const REQUEST_FAILED = 'That request couldn’t be completed. Try again.'
export const UNKNOWN_ERROR = 'That didn’t work. Try again.'
export const EMPTY_SEARCH = 'Nothing matches your search.'

export const STATUS_COPY = {
  disconnected: 'Connection lost. Reconnecting…',
  connecting: 'Starting audio…',
  offline: 'Audio is offline.',
  sleeping: 'Audio is sleeping.',
  waiting: 'Release keys and pedals to switch sounds.',
  preparing: 'Preparing the sound…',
} as const

const JOB_STATUS: Record<string, string> = {
  queued: 'Waiting…',
  uploading: 'Uploading…',
  downloading: 'Downloading…',
  running: 'Preparing…',
  failed: 'Failed',
  canceled: 'Canceled',
  done: 'Done',
}

/** Friendly label for a job status, used when the job has no message yet. */
export function jobStatusLabel(status: string): string {
  return JOB_STATUS[status] ?? 'Working…'
}

/** Progress line for an active transfer, falling back to the job's own message. */
export function jobProgressLabel(
  job: Pick<Job, 'status' | 'received' | 'size' | 'message'>,
): string {
  if (job.status === 'uploading' || job.status === 'downloading') {
    const verb = job.status === 'downloading' ? 'Downloading' : 'Uploading'
    if (job.size > 0) return verb + ' ' + transferProgress(job.received, job.size)
    if (job.received > 0) return verb + ' ' + size(job.received)
  }
  return job.message || jobStatusLabel(job.status)
}
