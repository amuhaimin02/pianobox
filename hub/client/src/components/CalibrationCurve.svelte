<script lang="ts">
  import { onDestroy } from 'svelte'
  import { curvePoints, pointLabels, type Color, type Point } from '../calibration'

  interface Props {
    mode: 'off' | 'split'
    white: Point[]
    black: Point[]
    color: Color
    disabled?: boolean
    both?: boolean
    class?: string
    onpreview?: (index: number, value: number) => void
    oncommit?: () => void
  }

  let {
    mode, white, black, color, disabled, both, class: className = '', onpreview, oncommit,
  }: Props = $props()
  let svg: SVGSVGElement | undefined = $state()
  let dragging = $state<{ index: number; pointer: number }>()
  const active = $derived(color === 'white' ? white : black)
  const whitePath = $derived(curvePoints(white))
  const blackPath = $derived(curvePoints(black))
  const off = $derived(mode === 'off')
  const ticks = [1, 32, 64, 96, 127] as const
  const gridTicks = [32, 64, 96] as const

  function outputAt(event: PointerEvent) {
    const element = svg
    const matrix = element?.getScreenCTM()
    if (!element || !matrix) return
    const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse())
    return 128 - point.y
  }

  function preview(event: PointerEvent, index: number) {
    const value = outputAt(event)
    if (value !== undefined) onpreview?.(index, value)
  }

  function start(event: PointerEvent, index: number) {
    if (disabled || dragging || !event.isPrimary || event.button !== 0) return
    event.preventDefault()
    dragging = { index, pointer: event.pointerId }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', end)
    window.addEventListener('pointercancel', end)
    window.addEventListener('blur', end)
    preview(event, index)
  }

  function move(event: PointerEvent) {
    if (dragging === undefined || event.pointerId !== dragging.pointer) return
    event.preventDefault()
    preview(event, dragging.index)
  }

  function end(event: Event) {
    if (dragging === undefined) return
    if (event instanceof PointerEvent && event.pointerId !== dragging.pointer) return
    cleanup()
    oncommit?.()
  }

  function cleanup() {
    window.removeEventListener('pointermove', move)
    window.removeEventListener('pointerup', end)
    window.removeEventListener('pointercancel', end)
    window.removeEventListener('blur', end)
    dragging = undefined
  }

  // iOS Safari can cancel pointer events for its own scroll or long-press
  // gestures even with touch-action: none. Non-passive touch listeners that
  // block the default action keep a drag that starts on a handle alive.
  function guardTouch(node: SVGElement) {
    const block = (event: TouchEvent) => {
      if (!disabled) event.preventDefault()
    }
    node.addEventListener('touchstart', block, { passive: false })
    node.addEventListener('touchmove', block, { passive: false })
    return {
      destroy() {
        node.removeEventListener('touchstart', block)
        node.removeEventListener('touchmove', block)
      },
    }
  }

  function nudge(event: KeyboardEvent, index: number) {
    if (disabled) return
    const amount = event.shiftKey ? 10 : 1
    let value: number
    if (event.key === 'ArrowUp') value = active[index][1] + amount
    else if (event.key === 'ArrowDown') value = active[index][1] - amount
    else if (event.key === 'Home') value = 1
    else if (event.key === 'End') value = 127
    else return
    event.preventDefault()
    onpreview?.(index, value)
    oncommit?.()
  }

  onDestroy(cleanup)
</script>

<svg bind:this={svg} class="curve{className ? ' ' + className : ''}" viewBox="-38 -18 180 180" role="group"
     aria-label="Key response curves"
     oncontextmenu={(event) => event.preventDefault()}>
  <rect class="curve-plot" x="1" y="1" width="126" height="126" aria-hidden="true" />
  {#each gridTicks as tick (tick)}
    <line x1={tick} y1="1" x2={tick} y2="127" class="curve-grid" aria-hidden="true" />
    <line x1="1" y1={128 - tick} x2="127" y2={128 - tick} class="curve-grid" aria-hidden="true" />
  {/each}
  {#each active as point (point[0])}
    <line x1={point[0]} y1="1" x2={point[0]} y2="127" class="curve-guide" aria-hidden="true" />
    <line x1="1" y1={128 - point[1]} x2="127" y2={128 - point[1]} class="curve-guide" aria-hidden="true" />
  {/each}
  <polyline points="1,127 127,1" class="curve-identity" aria-hidden="true" />
  <g class="curve-axes" aria-hidden="true">
    <path class="curve-axis-line" d="M1 1 V127 H127" />
    {#each ticks as tick (tick)}
      <line class="curve-tick" x1={tick} y1="127" x2={tick} y2="130.5" />
      <line class="curve-tick" x1="1" y1={128 - tick} x2="-2.5" y2={128 - tick} />
      <text class="curve-tick-label" x={tick} y="137" text-anchor="middle">{tick}</text>
      <text class="curve-tick-label" x="-4" y={128 - tick} dy="0.35em" text-anchor="end">{tick}</text>
    {/each}
  </g>
  <text class="curve-axis" x="64" y="153" text-anchor="middle">Input velocity</text>
  <text class="curve-axis" x="0" y="0" text-anchor="middle"
        transform="translate(-30 64) rotate(-90)">Output velocity</text>
  <polyline points={whitePath} class="curve-line white"
            class:inactive={!both && color !== 'white'} class:off={off} />
  <polyline points={blackPath} class="curve-line black"
            class:inactive={!both && color !== 'black'} class:off={off} />
  {#if !both}
    {#each active as point, index (point[0])}
      <g class="curve-handle" class:white={color === 'white'} class:black={color === 'black'}
         class:disabled={disabled}
         transform={`translate(${point[0]}, ${128 - point[1]})`}
         role="slider" aria-orientation="vertical" tabindex={disabled ? -1 : 0}
         aria-disabled={disabled ? 'true' : undefined}
         aria-label={`${pointLabels[index]} output velocity`} aria-valuemin="1"
         aria-valuemax="127" aria-valuenow={point[1]}
         aria-valuetext={`${pointLabels[index]}: input ${point[0]}, output ${point[1]}`}
         onpointerdown={(event) => start(event, index)}
         use:guardTouch
         onkeydown={(event) => nudge(event, index)}>
        <circle class="hit" r="12.5" />
        <circle class="dot" r="3.6" />
        <text class="curve-value" x="6" y="2.8">{point[1]}</text>
      </g>
    {/each}
  {/if}
</svg>

<style>
.curve {
  display: block; width: 100%; max-width: 22.5rem; aspect-ratio: 1; height: auto;
  margin-inline: auto;
  -webkit-user-select: none; user-select: none; -webkit-touch-callout: none;
}
.curve-plot { fill: var(--paper); stroke: var(--line); stroke-width: .75; }
.curve-grid { stroke: var(--line); stroke-width: .5; opacity: .55; pointer-events: none; }
.curve-axis-line {
  fill: none; stroke: var(--line-strong); stroke-width: 1; pointer-events: none;
}
.curve-tick { stroke: var(--line-strong); stroke-width: .75; pointer-events: none; }
.curve-tick-label {
  fill: var(--muted); font-size: 6px; font-variant-numeric: tabular-nums; pointer-events: none;
}
.curve-axis {
  fill: var(--muted); font-size: 7.5px; font-weight: var(--weight-bold);
  letter-spacing: .02em; pointer-events: none;
}
.curve-line { fill: none; stroke-width: 2; pointer-events: none; }
.curve-line.white { stroke: var(--accent); }
.curve-line.black { stroke: var(--ink); }
.curve-line.inactive { opacity: .3; stroke-width: 1.5; }
.curve-line.off { opacity: .3; }
.curve-identity {
  fill: none; stroke: var(--muted); stroke-width: .75; stroke-dasharray: 4 3;
  opacity: .5; pointer-events: none;
}
.curve-guide {
  stroke: var(--line-strong); stroke-width: .75; stroke-dasharray: 2.5 2.5;
  opacity: .6; pointer-events: none;
}
.curve-handle { cursor: ns-resize; outline: none; touch-action: none; }
.curve-handle .hit, .curve-handle .dot { touch-action: none; }
.curve-handle .hit { fill: transparent; pointer-events: all; }
.curve-handle .dot { fill: var(--surface); stroke: var(--accent); stroke-width: 2; }
.curve-handle.black .dot { stroke: var(--ink); }
.curve-handle:focus-visible .dot { stroke: var(--ink); stroke-width: 3; }
.curve-handle.disabled { pointer-events: none; opacity: .45; cursor: default; }
.curve-value {
  fill: var(--muted); font-size: 5.5px; font-variant-numeric: tabular-nums; pointer-events: none;
}
</style>
