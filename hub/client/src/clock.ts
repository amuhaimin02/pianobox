/**
 * Playback clock helpers.
 *
 * The engine publishes a position at a known instant. The UI advances that
 * sample with the local clock between updates, so `sampledAt` must be the
 * instant the sample describes - not the instant the HTTP/SSE response was
 * handled. Treating the two as equal turns every transport delay into a visible
 * backward jump.
 */

export interface PlaybackSample {
  position: number
  duration: number
  playing: boolean
  paused?: boolean
  speed?: number
  a?: number | null
  b?: number | null
}

/** Ignore runaway predictions after a suspended tab has been hidden for a while. */
export const MAX_PREDICTION = 5

/** A larger disagreement is a seek, loop wrap, or track change, not jitter. */
export const SNAP_SECONDS = 0.3

/** Never hold more than this much visual error while gliding to the truth. */
export const MAX_OFFSET = 0.3

/** Fraction of real time used to close a small disagreement between samples. */
export const CORRECTION_RATE = 0.12

export function clampPosition(value: number, duration: number): number {
  const limit = Number.isFinite(duration) && duration > 0 ? duration : 0
  return Math.max(0, Math.min(limit, value))
}

/** Fold a position into an A-B repeat range once it reaches B. */
export function wrapPosition(value: number, a?: number | null, b?: number | null): number {
  if (a == null || b == null || !(b > a) || value < b) return value
  return a + (value - b) % (b - a)
}

/** Position at `now` (ms) for a sample observed at `sampledAt` (ms). */
export function playbackPosition(
  sample: PlaybackSample | undefined, sampledAt: number, now: number,
): number {
  if (!sample) return 0
  const speed = Number.isFinite(sample.speed) && (sample.speed ?? 0) > 0 ? sample.speed! : 1
  let current = sample.position
  if (sample.playing && !sample.paused) {
    const elapsed = Math.min(MAX_PREDICTION, Math.max(0, now - sampledAt) / 1000)
    current = wrapPosition(current + elapsed * speed, sample.a, sample.b)
  }
  return clampPosition(current, sample.duration)
}

/** Advance a metronome phase in beats. */
export function advanceBeat(phase: number, bpm: number, seconds: number): number {
  const tempo = Number.isFinite(bpm) && bpm > 0 ? bpm : 1
  return phase + Math.max(0, seconds) * tempo / 60
}

/** Close a visual disagreement at a bounded rate without moving the audio. */
export function correctOffset(offset: number, speed: number, seconds: number): number {
  const step = CORRECTION_RATE * Math.abs(speed || 1) * Math.max(0, seconds)
  if (Math.abs(offset) <= step) return 0
  return offset - Math.sign(offset) * step
}

/**
 * JACK playback latency in seconds. The engine reports the position of the
 * block it just processed; that block reaches the speakers one buffer later.
 */
export function outputLatency(buffer = 0, periods = 0, rate = 48000): number {
  if (!(buffer > 0) || !(periods > 0) || !(rate > 0)) return 0
  return Math.min(0.1, buffer * periods / rate)
}
