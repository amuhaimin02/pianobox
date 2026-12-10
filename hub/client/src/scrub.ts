export interface ScrubPlayback {
  id?: string
  session?: string
  playing: boolean
  paused?: boolean
  duration?: number
}

/** Pause on scrub start, seek on drop, and resume only the same playback session. */
export function useScrub(
  playback: () => ScrubPlayback | undefined,
  pause: (paused: boolean, session?: string) => Promise<unknown>,
  seek: (position: number, session?: string) => Promise<void>,
  onError: (error: unknown) => void = () => {},
) {
  let queue: Promise<unknown> = Promise.resolve()
  let resume = false
  let source: ScrubPlayback | undefined
  let gesture = 0

  function isCurrent(value: ScrubPlayback) {
    const current = playback()
    return current && current.id === value.id && current.session === value.session
  }

  function enqueue(task: () => Promise<unknown>) {
    queue = queue.then(task).catch(onError)
  }

  function start() {
    gesture++
    const value = playback()
    const previous = source
    source = value
    const continuing = previous && isCurrent(previous) && resume
    resume = Boolean(value && (continuing || (value.playing && !value.paused)))
    if (value && resume) enqueue(async () => {
      if (isCurrent(value)) await pause(true, value.session)
    })
  }

  function finish(position: number) {
    const value = source
    const token = gesture
    enqueue(async () => {
      if (!value || token !== gesture || !isCurrent(value)) return
      const shouldResume = resume
      resume = false
      await seek(position, value.session)
      if (token !== gesture || !isCurrent(value)) return
      const duration = value.duration ?? 0
      if (shouldResume && (duration <= 0 || position < duration - .05)) {
        await pause(false, value.session)
      }
    })
    return queue
  }

  function cancel() {
    const value = source
    const token = gesture
    enqueue(async () => {
      if (!value || token !== gesture || !isCurrent(value)) return
      const shouldResume = resume
      resume = false
      if (shouldResume) await pause(false, value.session)
    })
    return queue
  }

  return { start, finish, cancel }
}
