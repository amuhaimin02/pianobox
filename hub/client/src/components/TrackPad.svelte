<script lang="ts">
  import { onMount } from 'svelte'
  import { Minus, Plus } from '@lucide/svelte'
  import { duration as formatDuration } from '../format'

  interface Props {
    duration?: number
    position?: number
    a?: number | null
    b?: number | null
    peaks?: Uint8Array
    peakRate?: number
    disabled?: boolean
    empty?: boolean
    label?: string
    sourceKey?: string | number
    onseek?: (position: number) => void
    onscrubStart?: () => void
    onscrubEnd?: (position: number | null) => void
  }

  let {
    duration = 0, position = 0, a = null, b = null,
    peaks, peakRate = 20, disabled = false, empty = false,
    label = 'Track position', sourceKey, onseek, onscrubStart, onscrubEnd,
  }: Props = $props()
  let host: HTMLElement | undefined = $state()
  let canvas: HTMLCanvasElement | undefined = $state()
  let dragging = $state(false)
  let shownPosition = $state(0)
  const minZoom = 1
  const maxZoom = 8
  const defaultZoom = 2
  const labelBand = 18
  let zoom = $state(defaultZoom)
  const noPeaks = new Uint8Array()
  const wave = $derived(peaks ?? noPeaks)
  let dragPosition: number | undefined
  let dragStartX = 0
  let dragStartPosition = 0
  let dragPointer: number | undefined
  let pending: number | undefined
  let pendingTimer: ReturnType<typeof setTimeout> | undefined
  let frame = 0
  let observer: ResizeObserver | undefined
  let themeObserver: MutationObserver | undefined
  let width = 0
  let height = 0
  let ratio = 1
  let shownAt = 0
  let peakMax = 255
  let colors = { accent: '#ea5849', muted: '#c6bbb0', ink: '#f6f1e9' }
  let pathCache: { wave: Uint8Array; width: number; height: number; scale: number;
                   rate: number; half: number; middle: number; left: number;
                   path: Path2D } | undefined

  function baseSpan() {
    return Math.min(20, Math.max(5, duration || 20))
  }
  function span() {
    return Math.max(1, baseSpan() / zoom)
  }
  function pxPerSecond() {
    return (width || 1) / span()
  }
  function clamp(value: number) {
    return Math.max(0, Math.min(duration || 0, value))
  }

  function readColors() {
    if (!host) return
    const style = getComputedStyle(host)
    const value = (name: string, fallback: string) => style.getPropertyValue(name).trim() || fallback
    colors = {
      accent: value('--accent-on-black', colors.accent),
      muted: value('--on-black-muted', colors.muted),
      ink: value('--on-black', colors.ink),
    }
  }

  function resize() {
    const element = host
    const surface = canvas
    if (!element || !surface) return
    const box = element.getBoundingClientRect()
    ratio = window.devicePixelRatio || 1
    width = Math.max(1, box.width)
    height = Math.max(1, box.height)
    surface.width = Math.round(width * ratio)
    surface.height = Math.round(height * ratio)
    readColors()
    requestPaint()
  }

  function requestPaint() {
    if (frame) return
    frame = requestAnimationFrame(paint)
  }

  function paint(now: number) {
    frame = 0
    const playhead = dragging && dragPosition !== undefined
      ? dragPosition : (pending ?? position)
    draw(playhead)
    if (now - shownAt > 120) {
      shownPosition = playhead
      shownAt = now
    }
  }

  function releasePending() {
    clearTimeout(pendingTimer)
    pendingTimer = undefined
    if (pending === undefined) return
    pending = undefined
    requestPaint()
  }

  /** Keep the dropped/keyboard target visible until the seek status arrives. */
  function holdPending(target: number) {
    pending = clamp(target)
    clearTimeout(pendingTimer)
    pendingTimer = setTimeout(releasePending, 1500)
    requestPaint()
  }

  function drawBars(context: CanvasRenderingContext2D, playhead: number, left: number,
                    scale: number, rate: number, half: number, middle: number) {
    const values = wave
    context.fillStyle = colors.accent
    const bar = Math.max(1, scale / rate - 0.35)
    const from = Math.max(0, Math.floor(left * rate))
    const to = Math.min(values.length - 1, Math.ceil((left + width / scale) * rate))
    for (let index = from; index <= to; index++) {
      const x = (index / rate - left) * scale
      if (x < -bar || x > width + bar) continue
      const amplitude = Math.pow(values[index] / peakMax, 0.65)
      const size = Math.max(1.2, amplitude * half * 2)
      context.globalAlpha = index / rate <= playhead ? 0.34 : 0.86
      context.fillRect(x - bar / 2, middle - size / 2, bar, size)
    }
    context.globalAlpha = 1
  }

  function wavePath(left: number, scale: number, rate: number,
                    half: number, middle: number): Path2D {
    const values = wave
    const path = new Path2D()
    const columns = Math.max(2, Math.ceil(width))
    const top: { x: number; y: number }[] = []
    const bottom: { x: number; y: number }[] = []
    for (let column = 0; column <= columns; column++) {
      const x = column / columns * width
      const from = Math.max(0, Math.floor((left + Math.max(0, x - .5) / scale) * rate))
      const to = Math.min(values.length - 1, Math.ceil((left + Math.min(width, x + .5) / scale) * rate))
      let value = 0
      for (let index = from; index <= to; index++) value = Math.max(value, values[index])
      const amplitude = Math.pow(value / peakMax, .65)
      const size = Math.max(.6, amplitude * half)
      top.push({ x, y: middle - size })
      bottom.push({ x, y: middle + size })
    }

    path.moveTo(top[0].x, top[0].y)
    for (let index = 1; index < top.length - 1; index++) {
      const point = top[index]
      const next = top[index + 1]
      path.quadraticCurveTo(point.x, point.y, (point.x + next.x) / 2, (point.y + next.y) / 2)
    }
    const lastTop = top[top.length - 1]
    path.lineTo(lastTop.x, lastTop.y)
    const lastBottom = bottom[bottom.length - 1]
    path.lineTo(lastBottom.x, lastBottom.y)
    for (let index = bottom.length - 2; index > 0; index--) {
      const point = bottom[index]
      const previous = bottom[index - 1]
      path.quadraticCurveTo(point.x, point.y, (point.x + previous.x) / 2, (point.y + previous.y) / 2)
    }
    path.lineTo(bottom[0].x, bottom[0].y)
    path.closePath()
    return path
  }

  /** Rebuild the smooth envelope only when it moved by a visible pixel. */
  function cachedPath(left: number, scale: number, rate: number,
                      half: number, middle: number): { path: Path2D; dx: number } {
    const cache = pathCache
    if (!cache || cache.wave !== wave || cache.width !== width || cache.height !== height
        || cache.scale !== scale || cache.rate !== rate || cache.half !== half
        || cache.middle !== middle || Math.abs((left - cache.left) * scale) > 2) {
      pathCache = {
        wave, width, height, scale, rate, half, middle, left,
        path: wavePath(left, scale, rate, half, middle),
      }
      return { path: pathCache.path, dx: 0 }
    }
    return { path: cache.path, dx: (cache.left - left) * scale }
  }

  function drawSmooth(context: CanvasRenderingContext2D, left: number, scale: number,
                      rate: number, half: number, middle: number) {
    const { path, dx } = cachedPath(left, scale, rate, half, middle)
    context.save()
    context.translate(dx, 0)
    context.fillStyle = colors.accent
    context.globalAlpha = 0.34
    context.fill(path)
    context.restore()
    context.save()
    context.beginPath()
    context.rect(width / 2, 0, width / 2, height)
    context.clip()
    context.translate(dx, 0)
    context.fillStyle = colors.accent
    context.globalAlpha = 0.9
    context.fill(path)
    context.restore()
  }

  function draw(playhead: number) {
    const surface = canvas
    const context = surface?.getContext('2d')
    if (!surface || !context) return
    context.setTransform(ratio, 0, 0, ratio, 0, 0)
    context.clearRect(0, 0, width, height)
    if (empty) return
    // Keep the time labels in their own strip so the zoom buttons cannot hide them.
    const plotHeight = Math.max(1, height - labelBand)
    const middle = plotHeight / 2
    const center = width / 2
    const visible = span()
    const scale = width / visible
    const left = playhead - visible / 2
    const right = playhead + visible / 2
    const values = wave
    const rate = peakRate > 0 ? peakRate : 20

    if (a != null && b != null && b > a) {
      const start = Math.max(0, (a - left) * scale)
      const finish = Math.min(width, (b - left) * scale)
      if (finish > start) {
        context.globalAlpha = 0.1
        context.fillStyle = colors.accent
        context.fillRect(start, 0, finish - start, plotHeight)
        context.globalAlpha = 1
      }
    }

    const step = visible > 15 ? 10 : visible > 10 ? 5 : visible > 4 ? 2 : 1
    context.strokeStyle = colors.muted
    context.globalAlpha = 0.38
    context.lineWidth = 1
    for (let time = Math.ceil(left / step) * step; time <= right; time += step) {
      const x = Math.round((time - left) * scale) + 0.5
      context.beginPath()
      context.moveTo(x, 0)
      context.lineTo(x, plotHeight)
      context.stroke()
    }
    context.globalAlpha = 1

    if (values.length) {
      const half = plotHeight * 0.42
      if (scale / rate < 1.6) drawSmooth(context, left, scale, rate, half, middle)
      else drawBars(context, playhead, left, scale, rate, half, middle)
    }

    context.fillStyle = colors.muted
    context.globalAlpha = 0.75
    context.fillRect(0, Math.round(middle), width, 1)
    context.globalAlpha = 1

    context.font = '600 10px "Geist Variable", Geist, sans-serif'
    context.textBaseline = 'top'
    for (let time = Math.ceil(left / step) * step; time <= right; time += step) {
      if (time < 0 || time > (duration || 0) + step) continue
      const x = (time - left) * scale
      if (x < 18 || x > width - 18 || Math.abs(x - center) < 16) continue
      context.fillStyle = colors.muted
      context.globalAlpha = 0.55
      context.textAlign = 'center'
      context.fillText(formatDuration(time), x, height - labelBand + 2)
    }
    context.globalAlpha = 1

    if (a != null) marker(context, colors.accent, (a - left) * scale, 'A', width, plotHeight)
    if (b != null) marker(context, colors.accent, (b - left) * scale, 'B', width, plotHeight)

    context.globalAlpha = 0.12
    context.fillStyle = colors.ink
    context.fillRect(center - 6, 0, 12, plotHeight)
    context.globalAlpha = 1
    context.fillStyle = colors.ink
    context.fillRect(Math.round(center) - 1, 0, 2, plotHeight)
    context.beginPath()
    context.moveTo(center - 5, plotHeight)
    context.lineTo(center + 5, plotHeight)
    context.lineTo(center, plotHeight - 7)
    context.closePath()
    context.fill()
  }

  function marker(context: CanvasRenderingContext2D, color: string, x: number,
                  text: string, canvasWidth: number, canvasHeight: number) {
    if (x < -10 || x > canvasWidth + 10) return
    context.strokeStyle = color
    context.globalAlpha = 0.8
    context.setLineDash([3, 3])
    context.beginPath()
    context.moveTo(x, 0)
    context.lineTo(x, canvasHeight)
    context.stroke()
    context.setLineDash([])
    context.fillStyle = color
    context.font = '700 10px "Geist Variable", Geist, sans-serif'
    context.textAlign = 'left'
    context.textBaseline = 'top'
    context.fillText(text, x + 4, 4)
    context.globalAlpha = 1
  }

  function applyZoom(value: number) {
    zoom = Math.max(minZoom, Math.min(maxZoom, value))
    shownAt = 0
    requestPaint()
  }

  function zoomIn() {
    if (!disabled) applyZoom(zoom * 2)
  }

  function zoomOut() {
    if (!disabled) applyZoom(zoom / 2)
  }

  function pointerDown(event: PointerEvent) {
    if (disabled || !duration || event.button !== 0 || dragPointer !== undefined) return
    event.preventDefault()
    releasePending()
    host?.focus({ preventScroll: true })
    host?.setPointerCapture(event.pointerId)
    dragPointer = event.pointerId
    dragging = true
    dragStartX = event.clientX
    dragStartPosition = position
    dragPosition = dragStartPosition
    onscrubStart?.()
    requestPaint()
  }

  function pointerMove(event: PointerEvent) {
    if (!dragging || event.pointerId !== dragPointer) return
    const target = clamp(dragStartPosition - (event.clientX - dragStartX) / pxPerSecond())
    dragPosition = target
    shownPosition = target
    requestPaint()
  }

  function pointerUp(event: PointerEvent) {
    if (host?.hasPointerCapture(event.pointerId)) host.releasePointerCapture(event.pointerId)
    if (!dragging || event.pointerId !== dragPointer) return
    const target = dragPosition ?? position
    dragging = false
    dragPointer = undefined
    dragPosition = undefined
    holdPending(target)
    onscrubEnd?.(clamp(target))
  }

  function pointerCancel(event: PointerEvent) {
    if (host?.hasPointerCapture(event.pointerId)) host.releasePointerCapture(event.pointerId)
    if (!dragging || event.pointerId !== dragPointer) return
    dragging = false
    dragPointer = undefined
    dragPosition = undefined
    releasePending()
    onscrubEnd?.(null)
    requestPaint()
  }

  function doubleClick() {
    if (disabled) return
    applyZoom(defaultZoom)
  }

  function keydown(event: KeyboardEvent) {
    if (disabled) return
    if (event.key === '+' || event.key === '=') {
      event.preventDefault()
      zoomIn()
      return
    }
    if (event.key === '-' || event.key === '_') {
      event.preventDefault()
      zoomOut()
      return
    }
    if (event.key === '0') {
      event.preventDefault()
      applyZoom(defaultZoom)
      return
    }
    const limit = duration || 0
    const step = event.shiftKey ? 1 : 5
    const current = pending ?? position
    let target: number | undefined
    if (event.key === 'ArrowLeft') target = current - step
    else if (event.key === 'ArrowRight') target = current + step
    else if (event.key === 'Home') target = 0
    else if (event.key === 'End') target = limit
    if (target === undefined) return
    event.preventDefault()
    holdPending(clamp(target))
    onseek?.(clamp(target))
  }

  $effect(() => {
    // The parent clock supplies a new position every frame while playing.
    const value = position
    if (pending !== undefined && Math.abs(value - pending) < .5) releasePending()
    duration
    a
    b
    requestPaint()
  })

  let previousSource: string | number | undefined
  $effect(() => {
    const value = sourceKey
    if (previousSource === undefined) {
      previousSource = value
      return
    }
    if (value !== previousSource) {
      previousSource = value
      releasePending()
      applyZoom(defaultZoom)
    }
  })

  $effect(() => {
    const values = wave
    peakMax = 1
    for (const value of values) peakMax = Math.max(peakMax, value)
    pathCache = undefined
    shownAt = 0
    requestPaint()
  })

  onMount(() => {
    resize()
    observer = new ResizeObserver(resize)
    if (host) observer.observe(host)
    themeObserver = new MutationObserver(() => {
      readColors()
      requestPaint()
    })
    themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    return () => {
      cancelAnimationFrame(frame)
      clearTimeout(pendingTimer)
      observer?.disconnect()
      themeObserver?.disconnect()
    }
  })

</script>

<div class="trackpad" class:dragging class:disabled class:empty>
  <div bind:this={host} class="trackpad-surface" role="slider"
       tabindex={disabled ? -1 : 0} aria-label={label} aria-orientation="horizontal"
       title="Drag to move through the track. Use the zoom buttons or +/− keys to zoom. Double-click to reset zoom."
       aria-valuemin="0" aria-valuemax={duration}
       aria-valuenow={Math.round(shownPosition * 10) / 10}
       aria-valuetext={formatDuration(shownPosition) + ' of ' + formatDuration(duration)}
       aria-disabled={disabled}
       onpointerdown={pointerDown} onpointermove={pointerMove}
       onpointerup={pointerUp} onpointercancel={pointerCancel}
       ondblclick={doubleClick} onkeydown={keydown}>
    <canvas bind:this={canvas} aria-hidden="true"></canvas>
    {#if empty}
      <span class="trackpad-note">Nothing playing</span>
    {:else if !wave.length && !disabled}
      <span class="trackpad-note">Preparing the waveform…</span>
    {/if}
  </div>
  {#if duration}
    <div class="trackpad-zoom" role="group" aria-label="Zoom">
      <button type="button" aria-label="Zoom out" title="Zoom out"
              disabled={disabled || zoom <= minZoom} onclick={zoomOut}>
        <Minus aria-hidden="true" />
      </button>
      <button type="button" aria-label="Zoom in" title="Zoom in"
              disabled={disabled || zoom >= maxZoom} onclick={zoomIn}>
        <Plus aria-hidden="true" />
      </button>
    </div>
  {/if}
</div>

<style>
.trackpad { position: relative; display: grid; gap: .35rem; min-width: 0; }
.trackpad-surface {
  position: relative; height: 100px; overflow: hidden;
  border-radius: var(--radius-sm);
  background: linear-gradient(180deg, #141211, #1c1917);
  cursor: grab; touch-action: pan-y; user-select: none;
}
.trackpad-surface:focus-visible { outline-offset: 2px; }
.trackpad.dragging .trackpad-surface { cursor: grabbing; }
.trackpad.disabled .trackpad-surface { cursor: default; opacity: .55; }
.trackpad.empty .trackpad-surface { opacity: 1; }
.trackpad-surface canvas { display: block; width: 100%; height: 100%; }
.trackpad-surface::after {
  content: ''; position: absolute; inset: 0; pointer-events: none;
  background: linear-gradient(90deg, var(--black) 0, transparent 5%, transparent 95%, var(--black) 100%);
  opacity: .45;
}
.trackpad-note {
  position: absolute; inset: 0; display: grid; place-items: center;
  padding-inline: 1rem; color: var(--on-black-muted); font-size: .82rem; font-weight: var(--weight-bold);
  text-align: center; pointer-events: none;
}
.trackpad-zoom {
  position: absolute; right: .45rem; bottom: calc(.4rem + 1.15rem); z-index: 1;
  display: flex; gap: .25rem;
}
.trackpad-zoom button {
  display: grid; place-items: center;
  width: 1.9rem; height: 1.9rem; min-height: 1.9rem; padding: 0;
  border-radius: 6px; background: rgb(17 15 14 / .78); color: var(--on-black);
  box-shadow: 0 1px 3px rgb(0 0 0 / .4); touch-action: manipulation;
}
.trackpad-zoom button:hover:not(:disabled) { background: rgb(17 15 14 / .94); color: var(--on-black); }
.trackpad-zoom button:disabled { opacity: .35; }
.trackpad-zoom :global(svg) { width: .9rem; height: .9rem; stroke-width: 2.1; }
</style>
