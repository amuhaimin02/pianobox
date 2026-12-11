import type { Preset, SlotName } from './types'

const notes = ['C', 'C♯', 'D', 'D♯', 'E', 'F', 'F♯', 'G', 'G♯', 'A', 'A♯', 'B']
export const noteName = (key: number) => notes[key % 12] + (Math.floor(key / 12) - 1)
export const pianoKeys = Array.from({ length: 88 }, (_, index) => index + 21)
export const gainDb = (value: number) => (value > 0 ? '+' : '') + Number(value.toFixed(1)) + ' dB'
export const clampGain = (value: number) => Math.max(-20, Math.min(20, Math.round(value * 10) / 10))
export const transposeLabel = (value: number) => (value > 0 ? '+' : '') + value
export const slots = { upper1: 'Upper 1', upper2: 'Upper 2', lower: 'Lower' } as const

export function presetInstrumentNames(preset?: Preset) {
  const order = Object.keys(slots) as SlotName[]
  return order.map(slot => preset?.slots[slot]?.instrument_name).filter(Boolean).join(' + ')
}

export function duration(seconds = 0) {
  const total = Math.max(0, Math.floor(seconds))
  const minutes = Math.floor(total / 60)
  const tail = String(total % 60).padStart(2, '0')
  return minutes < 60 ? minutes + ':' + tail
    : Math.floor(minutes / 60) + ':' + String(minutes % 60).padStart(2, '0') + ':' + tail
}

export function shortDuration(seconds = 0) {
  const total = Math.max(0, Math.round(seconds))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const tail = total % 60
  if (hours) return hours + 'h ' + String(minutes).padStart(2, '0') + 'm'
  return minutes ? minutes + 'm ' + String(tail).padStart(2, '0') + 's' : tail + 's'
}

export function dateTime(seconds = 0) {
  const moment = new Date(seconds * 1000)
  if (Number.isNaN(moment.getTime())) return ''
  return moment.toLocaleString(undefined, {
    year: 'numeric', month: 'numeric', day: 'numeric',
    hour: 'numeric', minute: '2-digit', hour12: true,
  }).replace(',', '')
}

export interface ActivityTimePart {
  value: string
  unit: 'h' | 'm' | 's'
}

export function activityTimeParts(seconds = 0): ActivityTimePart[] {
  const total = Math.max(0, Math.floor(seconds / 60))
  const hours = Math.floor(total / 60)
  const minutes = total % 60
  return hours
    ? [{ value: String(hours), unit: 'h' },
       { value: String(minutes).padStart(2, '0'), unit: 'm' }]
    : [{ value: String(minutes), unit: 'm' }]
}

export function activityTime(seconds = 0) {
  return activityTimeParts(seconds).map(part => part.value + part.unit).join(' ')
}

export function size(bytes: number) {
  if (bytes < 1000) return bytes + ' B'
  const units = ['KB', 'MB', 'GB', 'TB']
  const power = Math.min(4, Math.floor(Math.log(bytes) / Math.log(1000)))
  return Number((bytes / 1000 ** power).toFixed(2)) + ' ' + units[power - 1]
}

export function transferProgress(received: number, total: number) {
  if (total <= 0) return size(received)
  const percent = Math.min(100, Math.floor(100 * received / total))
  return percent + '% (' + size(received) + ' / ' + size(total) + ')'
}

export function speedLabel(value: number) {
  return value.toFixed(2) + '×'
}

