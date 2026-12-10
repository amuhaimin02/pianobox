<script lang="ts">
  import { noteName, pianoKeys } from '../format'
  import { layoutKeyboard } from '../keys'
  import type { HeldKey } from '../types'

  interface Props { notes: HeldKey[] }

  let { notes }: Props = $props()
  const { whiteKeys, blackKeys } = layoutKeyboard(pianoKeys)
  const held = $derived(new Map(notes
    .filter(note => note.key >= pianoKeys[0] && note.key <= pianoKeys[pianoKeys.length - 1])
    .map(note => [note.key, note.velocity] as const)))
  const label = $derived.by(() => {
    const names = pianoKeys.filter(key => held.has(key)).map(noteName)
    return names.length
      ? `88-key piano keyboard. Keys held: ${names.join(', ')}.`
      : '88-key piano keyboard. No keys held.'
  })
  function opacity(key: number) {
    const velocity = held.get(key)
    return velocity === undefined ? 1 : 0.55 + 0.45 * (velocity / 127)
  }
</script>

<svg class="keyboard" viewBox="0 0 520 68" role="img" aria-label={label}>
  {#each whiteKeys as item (item.key)}
    <rect class="key white" class:on={held.has(item.key)} x={item.x} y=".4"
          width={item.width} height="67.2" rx=".9" fill-opacity={opacity(item.key)} />
  {/each}
  {#each blackKeys as item (item.key)}
    <rect class="key black" class:on={held.has(item.key)} x={item.x} y=".4"
          width={item.width} height="42.5" rx=".7" fill-opacity={opacity(item.key)} />
  {/each}
</svg>

<style>
.keyboard { display: block; width: 100%; height: auto; margin-top: .1rem; }
.keyboard .key { stroke: #111; stroke-width: .3; transition: fill .1s ease, fill-opacity .16s ease; }
.keyboard .white { fill: #f7f1e8; }
.keyboard .black { fill: #22201d; }
.keyboard .key.on { fill: var(--accent-on-black); stroke: #6d110c; }
</style>
