import assert from 'node:assert/strict'
import { test } from 'node:test'
import { MOTION, heightDuration, motionDuration, shouldAnimateHeight } from '../src/motion.ts'

test('motion durations are snappy and ordered', () => {
  assert.equal(MOTION.page, 240)
  assert.ok(MOTION.panel >= 150 && MOTION.panel <= 260)
  assert.ok(MOTION.toastOut < MOTION.toastIn)
})

test('reduced motion collapses durations to zero', () => {
  assert.equal(motionDuration(240, true), 0)
  assert.equal(motionDuration(240, false), 240)
  assert.equal(motionDuration(0, false), 0)
})

test('height changes animate only when enabled, sized, and width-stable', () => {
  assert.equal(shouldAnimateHeight(100, 260, 300, 300, true), true)
  assert.equal(shouldAnimateHeight(0, 260, 300, 300, true), true)
  assert.equal(shouldAnimateHeight(100, 100.5, 300, 300, true), false)
  assert.equal(shouldAnimateHeight(100, 260, 300, 500, true), false)
  assert.equal(shouldAnimateHeight(100, 260, 300, 300, false), false)
})

test('height durations stay snappy and respect reduced motion', () => {
  assert.equal(heightDuration(0, true), 0)
  assert.equal(heightDuration(400, true), 0)
  assert.equal(heightDuration(0, false), 140)
  assert.ok(heightDuration(200, false) > heightDuration(0, false))
  assert.equal(heightDuration(10000, false), 280)
})
