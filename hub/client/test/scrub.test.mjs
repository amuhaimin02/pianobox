import assert from 'node:assert/strict'
import { test } from 'node:test'
import { useScrub } from '../src/scrub.ts'

function setup(playing = true, duration = 100) {
  const playback = { playing, duration }
  const calls = []
  const scrub = useScrub(
    () => playback,
    async paused => { calls.push(['pause', paused]) },
    async position => { calls.push(['seek', position]) },
  )
  return { playback, calls, scrub }
}

test('scrubbing pauses, seeks, and resumes playback', async () => {
  const { calls, scrub } = setup()
  scrub.start()
  await scrub.finish(42)
  assert.deepEqual(calls, [['pause', true], ['seek', 42], ['pause', false]])
})

test('scrubbing while paused only seeks', async () => {
  const { calls, scrub } = setup(false)
  scrub.start()
  await scrub.finish(12)
  assert.deepEqual(calls, [['seek', 12]])
})

test('dropping at the end stays paused', async () => {
  const { calls, scrub } = setup(true, 100)
  scrub.start()
  await scrub.finish(100)
  assert.deepEqual(calls, [['pause', true], ['seek', 100]])
})

test('canceling a scrub resumes without seeking', async () => {
  const { calls, scrub } = setup()
  scrub.start()
  await scrub.cancel()
  assert.deepEqual(calls, [['pause', true], ['pause', false]])
})

test('a newer scrub supersedes an unfinished drop', async () => {
  const playback = { playing: true, duration: 100 }
  const calls = []
  let pausedOnce = false
  let release
  const gate = new Promise(resolve => { release = resolve })
  const scrub = useScrub(
    () => playback,
    async paused => {
      calls.push(['pause', paused])
      if (paused && !pausedOnce) {
        pausedOnce = true
        await gate
      }
    },
    async position => { calls.push(['seek', position]) },
  )

  scrub.start()
  const first = scrub.finish(10)
  await Promise.resolve()
  scrub.start()
  const second = scrub.finish(20)
  release()
  await Promise.all([first, second])
  assert.deepEqual(calls, [['pause', true], ['pause', true], ['seek', 20], ['pause', false]])
})

test('a scrub of a previous playback session cannot seek or resume its replacement', async () => {
  let playback = { id: 'track', session: '1', playing: true, duration: 100 }
  const calls = []
  const scrub = useScrub(
    () => playback,
    async (paused, session) => { calls.push(['pause', paused, session]) },
    async (position, session) => { calls.push(['seek', position, session]) },
  )
  scrub.start()
  await Promise.resolve()
  playback = { ...playback, session: '2' }
  await scrub.finish(42)
  assert.deepEqual(calls, [['pause', true, '1']])
})

test('a rejected seek does not resume playback', async () => {
  const failure = new Error('The track changed.')
  const calls = []
  const scrub = useScrub(
    () => ({ session: '1', playing: true, duration: 100 }),
    async paused => { calls.push(paused) },
    async () => { throw failure },
    error => { calls.push(error) },
  )
  scrub.start()
  await scrub.finish(42)
  assert.deepEqual(calls, [true, failure])
})
