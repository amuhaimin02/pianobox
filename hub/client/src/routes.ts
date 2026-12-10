export interface HubRoute {
  path: string
  name: RouteName
  title: string
}

export type RouteName =
  | 'Home' | 'Setup' | 'Live' | 'Tracks' | 'Recordings' | 'Metronome' | 'Bluetooth'
  | 'Practice' | 'Settings' | 'Devices' | 'Controls' | 'General'
  | 'Calibration' | 'System'

export const routes: HubRoute[] = [
  { path: '/', name: 'Home', title: 'PianoBox' },
  { path: '/setup', name: 'Setup', title: 'Setup guide' },
  { path: '/live', name: 'Live', title: 'Live play' },
  { path: '/tracks', name: 'Tracks', title: 'Tracks' },
  { path: '/recordings', name: 'Recordings', title: 'Recordings' },
  { path: '/metronome', name: 'Metronome', title: 'Metronome' },
  { path: '/bluetooth', name: 'Bluetooth', title: 'Bluetooth' },
  { path: '/practice', name: 'Practice', title: 'Practice' },
  { path: '/settings', name: 'Settings', title: 'Settings' },
  { path: '/settings/devices', name: 'Devices', title: 'Devices' },
  { path: '/settings/controls', name: 'Controls', title: 'Controls' },
  { path: '/settings/general', name: 'General', title: 'General' },
  { path: '/settings/calibration', name: 'Calibration', title: 'Calibration' },
  { path: '/settings/system', name: 'System', title: 'System' },
]

export function normalizePath(pathname: string): string {
  const path = pathname.replace(/\/{2,}/g, '/')
  return path === '/' ? path : path.replace(/\/+$/, '') || '/'
}

export function matchRoute(pathname: string): HubRoute | undefined {
  const path = normalizePath(pathname)
  return routes.find(route => route.path === path)
}

export function parseQuery(search: string): Record<string, string | string[]> {
  const query: Record<string, string | string[]> = {}
  for (const [key, value] of new URLSearchParams(search)) {
    const current = query[key]
    if (current === undefined) query[key] = value
    else if (Array.isArray(current)) current.push(value)
    else query[key] = [current, value]
  }
  return query
}
