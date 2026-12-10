import type { Status } from './types'

export function shouldPromptSetup(status: Status | undefined, path: string): boolean {
  return status?.setup?.complete === false && path === '/'
}
