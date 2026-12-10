import assert from 'node:assert/strict'
import { test } from 'node:test'
import { jobProgressLabel, jobStatusLabel } from '../src/copy.ts'

test('job statuses read as plain language', () => {
  assert.equal(jobStatusLabel('queued'), 'Waiting…')
  assert.equal(jobStatusLabel('uploading'), 'Uploading…')
  assert.equal(jobStatusLabel('downloading'), 'Downloading…')
  assert.equal(jobStatusLabel('running'), 'Preparing…')
  assert.equal(jobStatusLabel('failed'), 'Failed')
  assert.equal(jobStatusLabel('canceled'), 'Canceled')
  assert.equal(jobStatusLabel('done'), 'Done')
})

test('an unknown job status still reads as progress', () => {
  assert.equal(jobStatusLabel('something-new'), 'Working…')
})

test('active transfers show percent and byte counts', () => {
  assert.equal(
    jobProgressLabel({ status: 'downloading', received: 34_500_000, size: 80_300_000 }),
    'Downloading 42% (34.5 MB / 80.3 MB)',
  )
  assert.equal(
    jobProgressLabel({ status: 'uploading', received: 1_500_000, size: 3_000_000 }),
    'Uploading 50% (1.5 MB / 3 MB)',
  )
  assert.equal(
    jobProgressLabel({ status: 'downloading', received: 34_500_000, size: 0 }),
    'Downloading 34.5 MB',
  )
})

test('job labels fall back to the message or status', () => {
  assert.equal(
    jobProgressLabel({ status: 'downloading', received: 0, size: 0, message: 'Connecting…' }),
    'Connecting…',
  )
  assert.equal(
    jobProgressLabel({ status: 'queued', received: 0, size: 0, message: 'Waiting to download.' }),
    'Waiting to download.',
  )
  assert.equal(jobProgressLabel({ status: 'running', received: 0, size: 0 }), 'Preparing…')
})
