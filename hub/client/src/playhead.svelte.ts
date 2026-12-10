import {
  MAX_OFFSET, SNAP_SECONDS, clampPosition, correctOffset, playbackPosition, wrapPosition,
} from './clock'
import { problem, refreshStatus, statusSampledAt, write } from './state.svelte.ts'

export interface Playback {
  id?: string
  session?: string
  position: number
  duration: number
  playing: boolean
  paused?: boolean
  speed?: number
  a?: number | null
  b?: number | null
}

interface Anchor {
  sample?: Playback
  sampledAt: number
}

export function createPlayhead(
  playback: () => Playback | undefined,
  sampledAt: () => number = statusSampledAt,
) {
  let shown = $state(0)
  let anchor: Anchor = { sampledAt: performance.now() }
  // Visual lead/lag used to absorb the small disagreement between samples.
  // It is applied to the drawing only; the engine position stays authoritative.
  let offset = 0
  let frame: number | undefined
  let lastTick = performance.now()

  const active = $derived.by(() => {
    const value = playback()
    return Boolean(value?.playing && !value.paused)
  })

  function present(position: number, sample: Playback | undefined) {
    const duration = sample?.duration ?? 0
    if (!sample?.playing || sample.paused) return clampPosition(position, duration)
    return clampPosition(wrapPosition(position + offset, sample.a, sample.b), duration)
  }

  function paint(now: number) {
    const sample = anchor.sample
    if (!sample) {
      shown = 0
      return
    }
    shown = present(playbackPosition(sample, anchor.sampledAt, now), sample)
  }

  function token() {
    const sample = anchor.sample
    return sample ? (sample.speed ?? 1) : 1
  }

  function tick(now: number) {
    const elapsed = Math.min(0.25, Math.max(0, (now - lastTick) / 1000))
    lastTick = now
    if (anchor.sample?.playing && !anchor.sample.paused) {
      offset = correctOffset(offset, token(), elapsed)
      paint(now)
    }
    frame = requestAnimationFrame(tick)
  }

  function start() {
    if (frame !== undefined) return
    lastTick = performance.now()
    frame = requestAnimationFrame(tick)
  }

  function stop() {
    if (frame !== undefined) cancelAnimationFrame(frame)
    frame = undefined
  }

  $effect(() => {
    const value = playback()
    const at = sampledAt()
    const now = performance.now()
    if (!value) {
      anchor = { sampledAt: now }
      offset = 0
      shown = 0
      return
    }

    const truth = playbackPosition(value, at, now)
    const previous = anchor.sample
    const predicted = previous
      ? present(playbackPosition(previous, anchor.sampledAt, now), previous)
      : truth
    const error = truth - predicted
    const changed = !previous || previous.id !== value.id
      || previous.session !== value.session
      || previous.playing !== value.playing
      || Boolean(previous.paused) !== Boolean(value.paused)

    anchor = { sample: value, sampledAt: at }
    if (changed || !value.playing || value.paused || !Number.isFinite(error)
        || Math.abs(error) > SNAP_SECONDS) {
      offset = 0
    } else {
      // Keep the display where it is at this instant and let the tick close
      // the gap. This is what removes the periodic backward jump.
      offset = Math.max(-MAX_OFFSET, Math.min(MAX_OFFSET, -error))
    }
    shown = present(truth, value)
  })

  $effect(() => {
    if (!active) {
      stop()
      return
    }
    start()
    return stop
  })

  $effect(() => {
    function visible() {
      if (document.hidden) return
      // A tab that was hidden for a while has an old anchor. Freeze the last
      // frame until the next status arrives instead of extrapolating the whole
      // hidden interval in one step.
      const now = performance.now()
      lastTick = now
      if (anchor.sample) {
        anchor = {
          sample: { ...anchor.sample, position: shown, playing: false },
          sampledAt: now,
        }
        offset = 0
        paint(now)
      }
      if (active) start()
    }
    document.addEventListener('visibilitychange', visible)
    return () => document.removeEventListener('visibilitychange', visible)
  })

  return {
    get position() { return shown },
  }
}

export async function seekPlayback(path: string, position: number, session?: string) {
  await write(path, { position, session })
  await refreshStatus()
}

export function useSeek(path: string) {
  let seekQueued: number | undefined
  let seeking = false

  return async function seek(target: number) {
    seekQueued = target
    if (seeking) return
    seeking = true
    try {
      while (seekQueued !== undefined) {
        const next = seekQueued
        seekQueued = undefined
        try {
          await seekPlayback(path, next)
        } catch (error) {
          problem(error)
        }
      }
    } finally {
      seeking = false
    }
  }
}
