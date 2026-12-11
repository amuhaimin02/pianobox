import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  activityTime, activityTimeParts, clampGain, dateTime, shortDuration, size, speedLabel,
  transferProgress, transposeLabel,
} from '../src/format.ts'

test('short durations read as minutes and seconds', () => {
  assert.equal(shortDuration(0), '0s')
  assert.equal(shortDuration(9), '9s')
  assert.equal(shortDuration(60), '1m 00s')
  assert.equal(shortDuration(154), '2m 34s')
  assert.equal(shortDuration(3600), '1h 00m')
  assert.equal(shortDuration(5040), '1h 24m')
})

test('file sizes use decimal units with trimmed zeroes', () => {
  assert.equal(size(512), '512 B')
  assert.equal(size(3480000), '3.48 MB')
  assert.equal(size(1500), '1.5 KB')
})

test('transfer progress shows percent and transferred bytes', () => {
  assert.equal(transferProgress(34_500_000, 80_300_000), '42% (34.5 MB / 80.3 MB)')
  assert.equal(transferProgress(0, 80_300_000), '0% (0 B / 80.3 MB)')
  assert.equal(transferProgress(80_300_000, 80_300_000), '100% (80.3 MB / 80.3 MB)')
  assert.equal(transferProgress(90_000_000, 80_300_000), '100% (90 MB / 80.3 MB)')
  assert.equal(transferProgress(34_500_000, 0), '34.5 MB')
})

test('timestamps show a numeric date and 12-hour time without a separator comma', () => {
  const label = dateTime(new Date(2026, 11, 8, 15, 45).getTime() / 1000)
  assert.ok(label.includes('2026'))
  assert.ok(label.includes('3:45 PM'))
  assert.ok(!label.includes('15:45'))
  assert.ok(!label.includes(','))
  assert.ok(dateTime(new Date(2026, 11, 8, 0, 5).getTime() / 1000).includes('12:05 AM'))
  assert.equal(dateTime(Number.NaN), '')
})

test('activity time is shown in whole hours and minutes', () => {
  assert.equal(activityTime(0), '0m')
  assert.equal(activityTime(59), '0m')
  assert.equal(activityTime(60), '1m')
  assert.equal(activityTime(3599), '59m')
  assert.equal(activityTime(3600), '1h 00m')
  assert.equal(activityTime(5040), '1h 24m')
  assert.equal(activityTime(36000), '10h 00m')
})

test('activity time parts separate values from unit suffixes', () => {
  assert.deepEqual(activityTimeParts(59), [{ value: '0', unit: 'm' }])
  assert.deepEqual(activityTimeParts(3600), [{ value: '1', unit: 'h' }, { value: '00', unit: 'm' }])
})

test('playback speed labels use two fixed decimals', () => {
  assert.equal(speedLabel(0.5), '0.50×')
  assert.equal(speedLabel(1), '1.00×')
  assert.equal(speedLabel(1.5), '1.50×')
  assert.equal(speedLabel(2), '2.00×')
})

test('transpose labels show signed semitones', () => {
  assert.equal(transposeLabel(-12), '-12')
  assert.equal(transposeLabel(0), '0')
  assert.equal(transposeLabel(2), '+2')
})

test('gain is clamped to the slider range and rounded to tenths', () => {
  assert.equal(clampGain(-25), -20)
  assert.equal(clampGain(-20), -20)
  assert.equal(clampGain(15.26), 15.3)
  assert.equal(clampGain(20), 20)
  assert.equal(clampGain(25), 20)
})
