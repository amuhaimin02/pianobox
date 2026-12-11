import type { SoundPreview } from './types'

export interface PickerOption {
  value: string | number
  label: string
  description?: string
  group?: string
  disabled?: boolean
  preview?: SoundPreview
}

export function filterPickerItems<T>(items: T[], query: string, text: (item: T) => string): T[] {
  const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  if (!terms.length) return items
  return items.filter(item => {
    const value = text(item).toLowerCase()
    return terms.every(term => value.includes(term))
  })
}

export function searchPlaceholder(total: number, noun: string): string {
  if (!total) return 'Search…'
  return `Search ${total} ${total === 1 ? noun : noun + 's'}`
}
