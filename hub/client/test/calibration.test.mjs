import assert from 'node:assert/strict'
import { test } from 'node:test'
import { clampOutput, curveTable, movePoint, velocityAverage } from '../src/calibration.ts'

test('the default points produce the identity response', () => {
  const table = curveTable([[40, 40], [79, 79], [104, 104]])
  assert.equal(table.length, 128)
  for (let input = 1; input <= 127; input++) {
    assert.equal(table[input], input)
  }
})

test('table endpoints and fixed anchors are respected', () => {
  const table = curveTable([[40, 49], [79, 88], [104, 106]])
  assert.equal(table[1], 1)
  assert.equal(table[127], 127)
  assert.equal(table[40], 49)
  assert.equal(table[79], 88)
  assert.equal(table[104], 106)
  for (let input = 1; input < 127; input++) {
    assert.ok(table[input] <= table[input + 1], `non-monotone at ${input}`)
  }
})

test('dragged outputs clamp between the neighbours and fixed endpoints', () => {
  const points = [[40, 40], [79, 79], [104, 104]]
  assert.equal(clampOutput(points, 0, 1), 1)
  assert.equal(clampOutput(points, 0, 80), 79)
  assert.equal(clampOutput(points, 1, 20), 40)
  assert.equal(clampOutput(points, 1, 120), 104)
  assert.equal(clampOutput(points, 2, 1), 79)
  assert.equal(clampOutput(points, 2, 200), 127)
  assert.deepEqual(movePoint(points, 1, 90), [[40, 40], [79, 90], [104, 104]])
})

test('captured velocity averages stay empty until notes arrive', () => {
  assert.equal(velocityAverage([]), undefined)
  assert.equal(velocityAverage([40, 60]), 50)
  assert.equal(velocityAverage([40, 60, 61]), 54)
  assert.equal(velocityAverage([1, 2]), 2)
})
