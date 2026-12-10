export const MIN_TRIM_SECONDS = 0.1

export interface TrimRange {
  start: number
  end: number
}

export function clampTrimPosition(value: number, duration: number) {
  const total = Number.isFinite(duration) ? Math.max(0, duration) : 0
  return Math.max(0, Math.min(total, Number.isFinite(value) ? value : 0))
}

export function initialTrimRange(duration: number): TrimRange {
  return { start: 0, end: clampTrimPosition(duration, duration) }
}

export function normalizeTrimRange(range: TrimRange, duration: number): TrimRange {
  const total = Number.isFinite(duration) ? Math.max(0, duration) : 0
  const start = clampTrimPosition(range.start, total)
  const end = Math.max(start, clampTrimPosition(range.end, total))
  return { start, end }
}

export function moveTrimEdge(
  range: TrimRange, edge: 'start' | 'end', position: number, duration: number,
): TrimRange {
  const total = Number.isFinite(duration) ? Math.max(0, duration) : 0
  const current = normalizeTrimRange(range, total)
  const target = clampTrimPosition(position, total)
  if (edge === 'start') {
    return {
      start: Math.min(target, Math.max(0, current.end - MIN_TRIM_SECONDS)),
      end: current.end,
    }
  }
  return {
    start: current.start,
    end: Math.max(target, Math.min(total, current.start + MIN_TRIM_SECONDS)),
  }
}

export function trimLength(range: TrimRange) {
  return Math.max(0, range.end - range.start)
}

export function trimRangeValid(range: TrimRange) {
  // Marked edges can land a few floating-point steps under the nominal minimum.
  return trimLength(range) >= MIN_TRIM_SECONDS - 1e-6
}

export function trimTime(seconds = 0) {
  const hundredths = Math.round(Math.max(0, seconds) * 100)
  const minutes = Math.floor(hundredths / 6000)
  const remainder = (hundredths % 6000) / 100
  return minutes + ':' + remainder.toFixed(2).padStart(5, '0')
}
