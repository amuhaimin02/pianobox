import assert from 'node:assert/strict'
import { test } from 'node:test'
import { matchRoute, normalizePath, parseQuery } from '../src/routes.ts'

test('routes match direct paths', () => {
  assert.equal(matchRoute('/')?.name, 'Home')
  assert.equal(matchRoute('/setup')?.name, 'Setup')
  assert.equal(matchRoute('/settings/general')?.name, 'General')
  assert.equal(matchRoute('/settings/display'), undefined)
  assert.equal(matchRoute('/missing'), undefined)
})

test('paths normalize duplicate and trailing slashes', () => {
  assert.equal(normalizePath('/'), '/')
  assert.equal(normalizePath('//live//'), '/live')
  assert.equal(normalizePath('/settings/system/'), '/settings/system')
})

test('query parsing keeps repeated values', () => {
  assert.deepEqual(parseQuery('?tab=samples'), { tab: 'samples' })
  assert.deepEqual(parseQuery('?tab=samples&tab=presets'), { tab: ['samples', 'presets'] })
  assert.deepEqual(parseQuery(''), {})
})
