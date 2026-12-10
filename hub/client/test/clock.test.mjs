import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  advanceBeat, clampPosition, correctOffset, outputLatency, playbackPosition, wrapPosition,
} from '../src/clock.ts'

function playing(overrides = {}) {
  return {
    position: 10, duration: 100, playing: true, paused: false, speed: 1,
    a: null, b: null, ...overrides,
  }
}

test('a playing sample advances by the time since it was observed', () => {
  assert.equal(playbackPosition(playing(), 1000, 1000), 10)
  assert.equal(playbackPosition(playing(), 1000, 1500), 10.5)
  // The sample is aged, not anchored at delivery: 500 ms already elapsed.
  assert.equal(playbackPosition(playing(), 0, 500), 10.5)
})

test('a paused sample stays at its reported position', () => {
  assert.equal(playbackPosition(playing({ paused: true }), 0, 5000), 10)
  assert.equal(playbackPosition(playing({ playing: false }), 0, 5000), 10)
})

test('speed scales the prediction', () => {
  assert.equal(playbackPosition(playing({ speed: 0.5 }), 0, 1000), 10.5)
  assert.equal(playbackPosition(playing({ speed: 2 }), 0, 1000), 12)
  assert.equal(playbackPosition(playing({ speed: 0 }), 0, 1000), 11)
})

test('A-B repeat folds at B and plays normally before A', () => {
  assert.equal(playbackPosition(playing({ position: 9, a: 5, b: 10 }), 0, 2000), 6)
  assert.equal(playbackPosition(playing({ position: 3, a: 5, b: 10 }), 0, 1000), 4)
  assert.equal(wrapPosition(11, 5, 10), 6)
  assert.equal(wrapPosition(4, 5, 10), 4)
  assert.equal(wrapPosition(6, 5, null), 6)
})

test('prediction is capped and clamped to the track', () => {
  assert.equal(playbackPosition(playing(), 0, 60_000), 15)
  assert.equal(playbackPosition(playing({ position: 99.5 }), 0, 2000), 100)
  assert.equal(clampPosition(-1, 100), 0)
  assert.equal(clampPosition(101, 100), 100)
  assert.equal(clampPosition(5, 0), 0)
})

test('missing samples read as zero', () => {
  assert.equal(playbackPosition(undefined, 0, 1000), 0)
})

test('beat phase advances at the engine tempo', () => {
  assert.equal(advanceBeat(0, 120, 0.5), 1)
  assert.equal(advanceBeat(1.5, 60, 1), 2.5)
  assert.equal(advanceBeat(0, 0, 60), 1)
  assert.equal(advanceBeat(0, 120, -1), 0)
})

test('correction closes the visual gap without overshooting', () => {
  assert.ok(Math.abs(correctOffset(0.1, 1, 0.5) - 0.04) < 1e-9)
  assert.equal(correctOffset(0.02, 1, 0.5), 0)
  assert.ok(Math.abs(correctOffset(-0.1, 1, 0.5) + 0.04) < 1e-9)
  assert.equal(correctOffset(0.5, 2, 0.01), 0.5 - 0.12 * 2 * 0.01)
})

test('output latency is derived from JACK buffers and bounded', () => {
  assert.ok(Math.abs(outputLatency(256, 2) - 512 / 48_000) < 1e-9)
  assert.equal(outputLatency(0, 2), 0)
  assert.equal(outputLatency(256, 0), 0)
  assert.equal(outputLatency(1_000_000, 100), 0.1)
})
