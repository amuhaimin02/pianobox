import { prefersReducedMotion } from 'svelte/motion'

/** Shared motion timings (ms) for Svelte transitions; CSS mirrors these in app.css. */
export const MOTION = {
  page: 240,
  panel: 180,
  popover: 160,
  list: 160,
  toastIn: 180,
  toastOut: 150,
  height: 220,
} as const

/** A transition duration of 0 when the user prefers reduced motion. */
export function motionDuration(ms: number, reduced: boolean): number {
  return reduced ? 0 : ms
}

/** Reactive reduced-motion-aware duration for use in transition parameters. */
export function motion(ms: number): number {
  return motionDuration(ms, prefersReducedMotion.current)
}

/**
 * Whether a measured size change should be animated as a height transition:
 * the feature must be enabled, the height must actually change, and the width
 * must be stable (width changes mean rotation/resize, which apply instantly).
 */
export function shouldAnimateHeight(
  previousHeight: number, nextHeight: number,
  previousWidth: number, nextWidth: number,
  enabled: boolean,
): boolean {
  return enabled
    && Math.abs(nextHeight - previousHeight) > 1
    && Math.abs(nextWidth - previousWidth) <= 1
}

/** Container-height duration: brisker for small changes, capped for large ones. */
export function heightDuration(delta: number, reduced: boolean): number {
  if (reduced) return 0
  return Math.round(Math.min(280, Math.max(140, 140 + delta * 0.25)))
}
