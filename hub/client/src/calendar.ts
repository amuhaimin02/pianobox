import type { ActivityMonth, ActivityMonthDay } from './types'

export const calendarSlots = 6 * 7

/** Lay out a month in a fixed six-week grid so loading never changes its height. */
export function calendarCells(month?: ActivityMonth): (ActivityMonthDay | null)[] {
  if (!month) return Array.from({ length: calendarSlots }, () => null)
  const cells: (ActivityMonthDay | null)[] = [
    ...Array.from({ length: month.first_weekday }, () => null),
    ...month.days,
  ]
  return [
    ...cells,
    ...Array.from({ length: Math.max(0, calendarSlots - cells.length) }, () => null),
  ]
}
