export const soundTabs = [
  { id: 'instruments', label: 'Instruments' },
  { id: 'presets', label: 'Presets' },
  { id: 'samples', label: 'Samples' },
] as const

export type SoundTab = typeof soundTabs[number]['id']

export function soundTab(value: unknown): SoundTab {
  const tab = Array.isArray(value) ? value[0] : value
  return soundTabs.find(item => item.id === tab)?.id ?? 'instruments'
}
