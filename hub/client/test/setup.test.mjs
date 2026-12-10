import assert from 'node:assert/strict'
import { test } from 'node:test'
import { shouldPromptSetup } from '../src/setup.ts'

const status = complete => ({ setup: { complete } })

test('setup opens automatically on Home until it is complete', () => {
  assert.equal(shouldPromptSetup(status(false), '/'), true)
  assert.equal(shouldPromptSetup(status(true), '/'), false)
  assert.equal(shouldPromptSetup(undefined, '/'), false)
  assert.equal(shouldPromptSetup({}, '/'), false)
})

test('setup never interrupts another route', () => {
  assert.equal(shouldPromptSetup(status(false), '/live'), false)
  assert.equal(shouldPromptSetup(status(false), '/setup'), false)
  assert.equal(shouldPromptSetup(status(false), '/settings'), false)
})
