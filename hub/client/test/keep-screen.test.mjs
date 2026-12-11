import assert from 'node:assert/strict'
import { test } from 'node:test'
import { parseKeepScreen, serializeKeepScreen } from '../src/keepScreen.ts'

test('keep screen is off unless stored as on', () => {
  assert.equal(parseKeepScreen('on'), true)
  assert.equal(parseKeepScreen('off'), false)
  assert.equal(parseKeepScreen(null), false)
  assert.equal(parseKeepScreen(undefined), false)
  assert.equal(parseKeepScreen(''), false)
  assert.equal(parseKeepScreen('yes'), false)
})

test('keep screen preference round-trips', () => {
  assert.equal(parseKeepScreen(serializeKeepScreen(true)), true)
  assert.equal(parseKeepScreen(serializeKeepScreen(false)), false)
})
