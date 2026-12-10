<script lang="ts">
  import { ChevronLeft, ChevronRight } from '@lucide/svelte'
  import { calendarCells } from '../calendar'
  import { activityTime } from '../format'
  import type { ActivityMonth, ActivityMonthDay } from '../types'

  interface Props {
    month?: ActivityMonth
    selected?: string
    loading?: boolean
    error?: boolean
    onprevious?: () => void
    onnext?: () => void
    onselect?: (day: string) => void
  }

  let { month, selected, loading, error, onprevious, onnext, onselect }: Props = $props()
  const weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
  const cells = $derived(calendarCells(month))
  const title = $derived(month?.label
    || (error ? 'Calendar unavailable' : 'Loading calendar…'))
  const atCurrentMonth = $derived(Boolean(
    month && month.today.slice(0, 7) === month.month))

  function heat(seconds: number) {
    if (!seconds) return ''
    const minutes = seconds / 60
    if (minutes < 15) return 'heat-1'
    if (minutes < 45) return 'heat-2'
    if (minutes < 90) return 'heat-3'
    return 'heat-4'
  }

  function future(day: ActivityMonthDay) {
    return Boolean(month && day.day > month.today)
  }

  function dayLabel(day: ActivityMonthDay) {
    const date = new Date(day.day + 'T12:00:00')
    const label = date.toLocaleDateString(undefined, {
      weekday: 'long', day: 'numeric', month: 'long',
    })
    const time = available(day)
    return (time ? day.dom + ' ' + time : day.dom) + ' — ' + label
      + (time ? '' : ' · no practice')
  }

  function available(day: ActivityMonthDay) {
    return day.seconds ? activityTime(day.seconds) : ''
  }
</script>

<section class="tracking-calendar" class:loading class:placeholder={!month}
         aria-label="Practice calendar" aria-busy={loading ? 'true' : undefined}>
  <div class="calendar-head">
    <button type="button" class="calendar-arrow" aria-label="Previous month" onclick={onprevious}>
      <ChevronLeft aria-hidden="true" />
    </button>
    <h2 class="calendar-title">{title}</h2>
    <button type="button" class="calendar-arrow" aria-label="Next month"
            disabled={!month || atCurrentMonth} onclick={onnext}>
      <ChevronRight aria-hidden="true" />
    </button>
  </div>
  <div class="calendar-grid">
    {#each weekdays as weekday (weekday)}
      <span class="calendar-weekday">{weekday}</span>
    {/each}
    {#each cells as day, index (day?.day ?? 'spacer-' + index)}
      {#if !day}
        <span class="calendar-spacer" aria-hidden="true"></span>
      {:else}
        <button type="button" class="calendar-day {heat(day.seconds)}"
                class:today={day.is_today} class:selected={day.day === selected}
                class:future={future(day)}
                disabled={future(day) || loading || error}
                aria-pressed={day.day === selected} aria-label={dayLabel(day)}
                onclick={() => onselect?.(day.day)}>
          <span class="calendar-dom">{day.dom}</span>
          {#if available(day)}<span class="calendar-minutes">{available(day)}</span>{/if}
        </button>
      {/if}
    {/each}
  </div>
</section>

<style>
.tracking-calendar { min-width: 0; }
.tracking-calendar.placeholder .calendar-spacer {
  border-radius: 7px; background: var(--paper); opacity: .55;
}
.calendar-head {
  display: flex; align-items: center; justify-content: space-between;
  gap: .4rem; margin-bottom: .65rem;
}
.calendar-title {
  margin: 0; font-size: 1.02rem; font-weight: var(--weight-bold);
  letter-spacing: -.02em; text-align: center; overflow-wrap: anywhere;
}
.calendar-arrow {
  display: grid; place-items: center; width: 2.75rem; height: 2.75rem;
  min-height: 2.75rem; padding: 0;
  border-radius: var(--radius-sm); background: transparent; color: var(--muted);
}
.calendar-arrow:hover:not(:disabled) { background: var(--surface-hover); color: var(--ink); }
.calendar-arrow :global(svg) { width: 1.2rem; height: 1.2rem; stroke-width: 1.9; }
.calendar-grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: .3rem; }
.calendar-weekday {
  padding-block: .15rem; text-align: center; color: var(--muted);
  font-size: .78rem; font-weight: var(--weight-bold);
}
.calendar-spacer { min-height: 3.6rem; }
.calendar-day {
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: .06rem; min-width: 0; min-height: 3.6rem; padding: .25rem .15rem;
  border-radius: 7px; background: var(--paper);
  color: var(--ink); font-size: .95rem; line-height: 1.15;
  transition: background-color .15s ease, color .15s ease;
}
.calendar-day:not(.selected):hover:not(:disabled) { background: var(--card-hover); }
.calendar-day.future { opacity: .32; }
.calendar-dom {
  color: var(--muted); font-variant-numeric: tabular-nums; font-weight: var(--weight-bold);
}
.calendar-day.heat-1 .calendar-dom {
  color: color-mix(in srgb, var(--accent) 38%, var(--muted));
}
.calendar-day.heat-2 .calendar-dom {
  color: color-mix(in srgb, var(--accent) 58%, var(--muted));
}
.calendar-day.heat-3 .calendar-dom {
  color: color-mix(in srgb, var(--accent) 78%, var(--muted));
}
.calendar-day.heat-4 .calendar-dom { color: var(--accent); }
.calendar-day.selected {
  background: var(--accent);
  color: var(--on-accent);
  box-shadow: none;
}
.calendar-day.selected .calendar-dom { color: var(--on-accent); }
.calendar-day.selected .calendar-minutes { opacity: .9; }
.calendar-minutes {
  max-width: 100%; overflow: hidden; color: inherit; opacity: .72; font-size: .66rem;
  line-height: 1.1; white-space: nowrap; text-overflow: ellipsis;
}

@media (max-width: 700px) {
    .calendar-grid { gap: .22rem; }
    .calendar-spacer { min-height: 3.1rem; }
    .calendar-day { min-height: 3.1rem; padding: .25rem .08rem; font-size: .85rem; }
    .calendar-minutes { font-size: .6rem; }
}
</style>
