/**
 * Metronome beat helpers.
 *
 * The engine publishes its one-based click count and the fraction of the
 * current beat already elapsed. Clients advance an absolute phase (in beats)
 * with the tempo the engine is actually running, then map that phase onto the
 * visible strip. Keeping the phase continuous means a tempo change only alters
 * future ticks instead of reinterpreting the time since the last status.
 */

/** Highlighted beat (zero-based, or -1 between single-marker pulses). */
export function beatIndex(phase: number, beats: number): number {
  const count = Math.max(1, Math.floor(beats) || 0)
  if (!Number.isFinite(phase) || phase < 0) return 0
  const steps = Math.floor(phase)
  if (count === 1 && phase - steps >= 0.4) return -1
  return ((steps % count) + count) % count
}

/**
 * Highlighted metronome beat from the engine's one-based click count, phase,
 * tempo, and the time since the status carrying them was observed.
 */
export function metronomeBeat(
  beat: number, phase: number, bpm: number, elapsed: number, beats: number,
): number {
  if (!Number.isFinite(beat) || beat < 1) return 0
  const tempo = Number.isFinite(bpm) && bpm > 0 ? bpm : 1
  const period = 60 / tempo
  const within = Number.isFinite(phase) ? Math.min(1, Math.max(0, phase)) : 0
  return beatIndex(beat - 1 + within + Math.max(0, elapsed) / period, beats)
}
