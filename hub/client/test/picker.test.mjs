import assert from 'node:assert/strict'
import { test } from 'node:test'
import { filterPickerItems, searchPlaceholder } from '../src/picker.ts'

const items = [
  { name: 'Studio Upright', group: 'Piano' },
  { name: 'Electric Piano', group: 'Keys' },
  { name: 'Concert Grand', group: 'Piano' },
]

test('an empty search keeps every item', () => {
  assert.deepEqual(filterPickerItems(items, '  ', item => item.name), items)
})

test('search matches every term in the item text', () => {
  assert.deepEqual(
    filterPickerItems(items, 'piano upright', item => item.name + ' ' + item.group),
    [items[0]],
  )
  assert.deepEqual(
    filterPickerItems(items, 'piano', item => item.name + ' ' + item.group),
    [items[0], items[1], items[2]],
  )
})

test('search is case-insensitive and reports no matches', () => {
  assert.deepEqual(
    filterPickerItems(items, 'ELECTRIC', item => item.name),
    [items[1]],
  )
  assert.deepEqual(filterPickerItems(items, 'organ', item => item.name), [])
})

test('the search placeholder names the available items', () => {
  assert.equal(searchPlaceholder(26, 'preset'), 'Search 26 presets')
  assert.equal(searchPlaceholder(1, 'sample'), 'Search 1 sample')
  assert.equal(searchPlaceholder(0, 'track'), 'Search…')
})
