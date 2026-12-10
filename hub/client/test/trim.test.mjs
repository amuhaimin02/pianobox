import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  clampTrimPosition, initialTrimRange, moveTrimEdge, normalizeTrimRange, trimLength,
  trimRangeValid, trimTime,
} from '../src/trim.ts'

test('initial range covers the recording', () => {
  assert.deepEqual(initialTrimRange(42.5), { start: 0, end: 42.5 })
  assert.deepEqual(initialTrimRange(0), { start: 0, end: 0 })
  assert.deepEqual(initialTrimRange(-1), { start: 0, end: 0 })
})

test('positions stay inside the recording', () => {
  assert.equal(clampTrimPosition(-2, 30), 0)
  assert.equal(clampTrimPosition(40, 30), 30)
  assert.equal(clampTrimPosition(12.5, 30), 12.5)
  assert.equal(clampTrimPosition(Number.NaN, 30), 0)
})

test('moving an edge keeps a minimum range', () => {
  const range = { start: 5, end: 10 }
  assert.deepEqual(moveTrimEdge(range, 'start', 9.98, 20), { start: 9.9, end: 10 })
  assert.deepEqual(moveTrimEdge(range, 'start', -1, 20), { start: 0, end: 10 })
  assert.deepEqual(moveTrimEdge(range, 'end', 5.02, 20), { start: 5, end: 5.1 })
  assert.deepEqual(moveTrimEdge(range, 'end', 25, 20), { start: 5, end: 20 })
})

test('a range shorter than the minimum still clamps safely', () => {
  assert.deepEqual(moveTrimEdge({ start: 0, end: 0.05 }, 'start', 0.04, 0.05),
                   { start: 0, end: 0.05 })
  assert.deepEqual(moveTrimEdge({ start: 0, end: 0.05 }, 'end', 0.04, 0.05),
                   { start: 0, end: 0.05 })
})

test('normalizing repairs an inverted range', () => {
  assert.deepEqual(normalizeTrimRange({ start: 8, end: 3 }, 10), { start: 8, end: 8 })
  assert.deepEqual(normalizeTrimRange({ start: -2, end: 30 }, 10), { start: 0, end: 10 })
})

test('length and time labels are precise', () => {
  assert.equal(trimLength({ start: 2, end: 2.5 }), 0.5)
  assert.equal(trimLength({ start: 3, end: 2 }), 0)
  assert.equal(trimTime(0), '0:00.00')
  assert.equal(trimTime(12.345), '0:12.35')
  assert.equal(trimTime(59.999), '1:00.00')
  assert.equal(trimTime(125.5), '2:05.50')
})

test('a marked minimum range survives floating-point rounding', () => {
  const range = moveTrimEdge({ start: 5, end: 10 }, 'end', 5, 20)
  assert.ok(trimLength(range) < 0.1)
  assert.equal(trimRangeValid(range), true)
  assert.equal(trimRangeValid({ start: 0, end: 0.09 }), false)
})
