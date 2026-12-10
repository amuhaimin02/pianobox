import { untrack } from 'svelte'
import { invalidate, problem, write } from './state.svelte.ts'

class DraftState<Source, Draft extends object> {
  draft = $state<Draft>()
  dirty = $state(false)
  busy = $state(false)
  readonly #data: () => Source | undefined
  readonly #initial: (value: Source) => Draft
  readonly #refresh: () => Promise<void>
  readonly #partial: boolean
  #original: Draft | undefined

  constructor(
    path: string,
    data: () => Source | undefined,
    initial: (value: Source) => Draft,
    refresh: () => Promise<void>,
    partial: boolean,
  ) {
    this.#data = data
    this.#initial = initial
    this.#refresh = refresh
    this.#partial = partial
    this.#path = path
    $effect(() => {
      this.#data()
      untrack(() => {
        if (!this.dirty && !this.busy) this.reset()
      })
    })
  }

  readonly #path: string

  reset() {
    const value = this.#data()
    if (!value) return
    const next = this.#initial(value)
    if (this.#partial) this.#original = next
    this.draft = next
    this.dirty = false
  }

  async save() {
    const current = this.draft
    if (!current || this.busy) return
    this.busy = true
    try {
      const baseline = this.#original
      const snapshot = $state.snapshot(current) as Draft
      const payload = this.#partial && baseline
        ? Object.fromEntries(Object.entries(snapshot)
          .filter(([key, value]) => value !== Reflect.get(baseline, key)))
        : snapshot
      if (Object.keys(payload).length) await write(this.#path, payload, 'PATCH')
      await this.#refresh()
      this.reset()
      invalidate()
    } catch (error) {
      problem(error)
    } finally {
      this.busy = false
    }
  }

  apply() {
    this.dirty = true
    void this.save()
  }
}

export function createDraft<Source, Draft extends object>(
  path: string,
  data: () => Source | undefined,
  initial: (value: Source) => Draft,
  refresh: () => Promise<void>,
  partial = false,
) {
  return new DraftState(path, data, initial, refresh, partial)
}
