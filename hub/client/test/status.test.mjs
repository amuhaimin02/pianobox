import assert from 'node:assert/strict'
import { test } from 'node:test'
import { statusStrip } from '../src/status.ts'

function status(overrides = {}) {
  return {
    available: true, volumes: {}, active: 0, active_kind: '', pending: 0,
    pending_kind: '', metronome: false, outputs: [], ...overrides,
  }
}

test('a disconnected hub wins over a stale engine status', () => {
  const strip = statusStrip(true, status())
  assert.equal(strip.tone, 'error')
  assert.equal(strip.text, 'Connection lost. Reconnecting…')
  assert.equal(strip.devices, false)
})

test('the strip waits for the first status payload', () => {
  assert.deepEqual(statusStrip(false), {
    tone: 'pending', text: 'Starting audio…', devices: false,
  })
})

test('a sleeping engine offers a wake action', () => {
  assert.deepEqual(statusStrip(false, status({
    available: false, sleeping: true,
  })), {
    tone: 'pending', text: 'Audio is sleeping.', devices: false, wake: true,
  })
})

test('an unavailable engine shows its message and the Devices link', () => {
  const strip = statusStrip(false, status({
    available: false,
    message: 'Audio is starting…',
  }))
  assert.equal(strip.tone, 'error')
  assert.equal(strip.text, 'Audio is starting…')
  assert.equal(strip.devices, true)
  assert.equal(statusStrip(false, status({ available: false })).text, 'Audio is offline.')
})

test('an engine error takes priority over playback activity', () => {
  const strip = statusStrip(false, status({ error: 'The sound could not be loaded.', busy: true }))
  assert.deepEqual(strip, {
    tone: 'error', text: 'The sound could not be loaded.', devices: false,
  })
})

test('sound-switch waits use the same strip', () => {
  assert.deepEqual(statusStrip(false, status({ busy: true, waiting: true })), {
    tone: 'pending', text: 'Release keys and pedals to switch sounds.', devices: false,
  })
  assert.equal(statusStrip(false, status({ busy: true })).text, 'Preparing the sound…')
})

test('a ready engine needs no strip', () => {
  assert.equal(statusStrip(false, status()), undefined)
})
