import assert from 'node:assert/strict'
import { test } from 'node:test'
import { beatIndex, metronomeBeat } from '../src/beat.ts'

test('an absolute phase maps directly onto the strip', () => {
  assert.equal(beatIndex(0, 4), 0)
  assert.equal(beatIndex(1.2, 4), 1)
  assert.equal(beatIndex(3.9, 4), 3)
  assert.equal(beatIndex(4, 4), 0)
  assert.equal(beatIndex(7.5, 4), 3)
  assert.equal(beatIndex(-1, 4), 0)
})

test('the single marker pulses on the fractional phase', () => {
  assert.equal(beatIndex(6, 1), 0)
  assert.equal(beatIndex(6.39, 1), 0)
  assert.equal(beatIndex(6.4, 1), -1)
  assert.equal(beatIndex(7, 1), 0)
})

test('the first engine click highlights the first beat', () => {
  assert.equal(metronomeBeat(1, 0, 120, 0, 4), 0)
})

test('beats advance with elapsed time at the current tempo', () => {
  assert.equal(metronomeBeat(1, 0, 120, 0.49, 4), 0)
  assert.equal(metronomeBeat(1, 0, 120, 0.5, 4), 1)
  assert.equal(metronomeBeat(1, 0, 120, 1.0, 4), 2)
  assert.equal(metronomeBeat(1, 0, 60, 3.0, 4), 3)
})

test('the engine phase places the marker inside the current beat', () => {
  // 75% through the beat, so the next click is near.
  assert.equal(metronomeBeat(3, 0.75, 120, 0, 4), 2)
  assert.equal(metronomeBeat(3, 0.75, 120, 0.25, 4), 3)
  // The click between two status polls still advances the marker.
  assert.equal(metronomeBeat(2, 0.9, 120, 0.2, 4), 2)
})

test('the bar wraps at the beat count', () => {
  assert.equal(metronomeBeat(4, 0, 120, 0, 4), 3)
  assert.equal(metronomeBeat(5, 0, 120, 0, 4), 0)
  assert.equal(metronomeBeat(9, 0, 120, 0, 4), 0)
})

test('one beat and zero beats pulse the single marker at each click', () => {
  for (const beats of [1, 0]) {
    assert.equal(metronomeBeat(7, 0, 120, 0, beats), 0)
    assert.equal(metronomeBeat(7, 0.4, 120, 0, beats), -1)
    assert.equal(metronomeBeat(7, 0, 120, 0.49, beats), -1)
    assert.equal(metronomeBeat(7, 0, 120, 0.5, beats), 0)
    assert.equal(metronomeBeat(7, 0.9, 500, 0.02, beats), 0)
  }
})

test('missing or stopped engine beats stay on the first marker', () => {
  assert.equal(metronomeBeat(0, 0, 120, 2, 4), 0)
  assert.equal(metronomeBeat(Number.NaN, 0, 120, 2, 4), 0)
})

test('invalid tempo and phase do not break the marker', () => {
  assert.equal(metronomeBeat(1, 0, 0, 60, 4), 1)
  assert.equal(metronomeBeat(1, Number.NaN, 120, 0, 4), 0)
  assert.equal(metronomeBeat(1, 0, 120, -5, 4), 0)
})
