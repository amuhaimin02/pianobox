<script lang="ts">
  import { pianoKeys } from '../format'
  import { layoutKeyboard } from '../keys'
  import PianoKeyboard from './PianoKeyboard.svelte'

  let { amount }: { amount: number } = $props()
  const middle = 60
  const { whiteKeys } = layoutKeyboard(pianoKeys)
  const anchors = [whiteKeys[0], whiteKeys.find(key => key.key === middle)!, whiteKeys.at(-1)!]
  const width = whiteKeys.length * whiteKeys[0].width
  const middlePosition = 100 * center(anchors[1]) / width
  const touches = [
    { label: 'Soft', name: 'soft', velocity: 40 },
    { label: 'Hard', name: 'hard', velocity: 104 },
    { label: 'Medium', name: 'medium', velocity: 79 },
  ]

  function center(key: (typeof whiteKeys)[number]) {
    return key.x + key.width / 2
  }

  function points(velocity: number) {
    // The engine's taper evaluated at representative calibrated velocities.
    const touch = (velocity - 1) / 126
    const shift = 32 * touch * (1 - touch) * amount / 100
    return anchors.map((key, index) =>
      `${center(key)},${32 - (index - 1) * shift * 3}`).join(' ')
  }
</script>

<figure class="response-preview" aria-label={amount
  ? 'Velocity adjustment across the keyboard. Bass decreases, middle C stays neutral, and treble increases. Medium touch changes the most.'
  : 'Velocity adjustment across the keyboard. No change at any key.'}>
  <figcaption>
    <span>Velocity change</span>
    <span class="legend">
      <span class="soft">Soft</span>
      <span class="medium">Medium</span>
      <span class="hard">Hard</span>
    </span>
  </figcaption>
  <div class="preview-grid" aria-hidden="true">
    <div class="scale"><span>+8</span><span>0</span><span>−8</span></div>
    <svg class="plot" viewBox="0 0 {width} 64" preserveAspectRatio="none">
      <path class="guide" d="M0 8 H{width} M0 32 H{width} M0 56 H{width} M{center(anchors[1])} 8 V64" />
      {#each touches as touch (touch.name)}
        <polyline class={touch.name} points={points(touch.velocity)} />
      {/each}
    </svg>
    <div class="piano">
      <PianoKeyboard notes={[]} />
      <div class="registers" style:--middle-position={middlePosition + '%'}>
        <span>Bass</span><span>Middle C</span><span>Treble</span>
      </div>
    </div>
  </div>
</figure>

<style>
  .response-preview { margin: 0; color: var(--muted); font-size: .78rem; }
  figcaption { display: flex; flex-wrap: wrap; justify-content: space-between; gap: .3rem .8rem; }
  .legend { display: flex; flex-wrap: wrap; gap: .25rem .65rem; }
  .legend span { display: inline-flex; align-items: center; gap: .25rem; }
  .legend span::before { content: ''; inline-size: .85rem; border-top: 2px solid var(--accent); }
  .legend .soft::before { border-top-style: dashed; }
  .legend .hard::before { border-top-style: dotted; }
  .preview-grid { display: grid; grid-template-columns: auto minmax(0, 1fr); column-gap: .35rem; }
  .scale {
    display: grid; grid-template-rows: repeat(3, 1fr); align-items: center;
    text-align: end; font-variant-numeric: tabular-nums;
  }
  .plot { display: block; width: 100%; height: 4rem; overflow: visible; }
  .guide, polyline { fill: none; vector-effect: non-scaling-stroke; }
  .guide { stroke: var(--control-line); stroke-dasharray: 2 3; }
  polyline { stroke: var(--accent); stroke-width: 2; stroke-linecap: round; }
  polyline.soft { stroke-dasharray: 4 4; }
  polyline.hard { stroke-dasharray: 1 4; }
  .piano { grid-column: 2; }
  .registers { position: relative; display: flex; justify-content: space-between; margin-top: .2rem; }
  .registers span:nth-child(2) {
    position: absolute; inset-inline-start: var(--middle-position); transform: translateX(-50%);
  }
</style>
