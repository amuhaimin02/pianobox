export const KEEP_SCREEN_STORAGE_KEY = 'pianobox.keep-screen-on'

export function parseKeepScreen(value: string | null | undefined): boolean {
  return value === 'on'
}

export function serializeKeepScreen(enabled: boolean): string {
  return enabled ? 'on' : 'off'
}
