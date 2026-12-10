import assert from 'node:assert/strict'
import { test } from 'node:test'
import { calendarCells, calendarSlots } from '../src/calendar.ts'

function month(count, firstWeekday) {
  return {
    month: '2026-02',
    label: 'February 2026',
    first_weekday: firstWeekday,
    today: '2026-02-16',
    days: Array.from({ length: count }, (_, index) => ({
      day: '2026-02-' + String(index + 1).padStart(2, '0'),
      dom: index + 1,
      weekday: (firstWeekday + index) % 7,
      seconds: 0,
      sessions: 0,
      is_today: false,
    })),
  }
}

test('calendar keeps a fixed six-week grid while loading', () => {
  const cells = calendarCells()
  assert.equal(cells.length, calendarSlots)
  assert.equal(calendarSlots, 42)
  assert.ok(cells.every(cell => cell === null))
})

test('calendar offsets the first day and pads the rest of the grid', () => {
  const source = month(28, 0)
  const cells = calendarCells(source)
  assert.equal(cells.length, 42)
  assert.deepEqual(cells.slice(0, 28), source.days)
  assert.ok(cells.slice(28).every(cell => cell === null))
})

test('a long month starting on Sunday still fits six weeks', () => {
  const source = month(31, 6)
  const cells = calendarCells(source)
  assert.equal(cells.length, 42)
  assert.ok(cells.slice(0, 6).every(cell => cell === null))
  assert.equal(cells[6]?.dom, 1)
  assert.equal(cells[36]?.dom, 31)
  assert.ok(cells.slice(37).every(cell => cell === null))
})

test('midweek months pad to the same height', () => {
  const source = month(30, 3)
  const cells = calendarCells(source)
  assert.equal(cells.length, 42)
  assert.ok(cells.slice(0, 3).every(cell => cell === null))
  assert.equal(cells[3]?.dom, 1)
  assert.ok(cells.slice(33).every(cell => cell === null))
})
