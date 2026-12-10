import assert from 'node:assert/strict'
import { test } from 'node:test'
import { decodePeaks } from '../src/waveform.ts'

test('waveform envelopes decode from base64', () => {
  assert.deepEqual([...decodePeaks('AQID/w==')], [1, 2, 3, 255])
  assert.deepEqual([...decodePeaks()], [])
  assert.deepEqual([...decodePeaks('not base64!')], [])
})
