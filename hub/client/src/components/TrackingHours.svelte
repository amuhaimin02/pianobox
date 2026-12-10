<script lang="ts">
  import { activityTime } from '../format'

  interface Props {
    hours: number[]
    label: string
    today?: boolean
    loading?: boolean
    summaryLabel?: string
    total?: number
  }

  let { hours, label, today, loading, summaryLabel, total }: Props = $props()
  const currentHour = new Date().getHours()
  const peak = $derived(Math.max(1, ...hours))

  function barHeight(seconds: number) {
    if (!seconds) return '2px'
    return Math.max(3, Math.round((seconds / peak) * 100)) + '%'
  }

  function clockHour(hour: number) {
    return (hour % 12 || 12) + (hour % 24 < 12 ? ' AM' : ' PM')
  }

  function hourLabel(hour: number) {
    return clockHour(hour) + '–' + clockHour((hour + 1) % 24)
  }

  function description(seconds: number, hour: number) {
    return hourLabel(hour) + ' · ' + (seconds ? activityTime(seconds) : 'no practice')
  }

  function axisHour(hour: number) {
    return hour % 6 === 0 ? clockHour(hour) : ''
  }
</script>

<section class="tracking-hours" class:loading
         aria-label={'Practice time by hour for ' + label}
         aria-busy={loading ? 'true' : undefined}>
  <div class="hours-plot">
    <p class="hours-summary">
      <strong class="hours-summary-total" class:placeholder={total === undefined}>
        {total === undefined ? '—' : activityTime(total)}
      </strong>
      <span class="hours-summary-label">{summaryLabel ?? label}</span>
    </p>
    <div class="hours-chart" role="list">
      {#each hours as seconds, hour (hour)}
        <div class="hour" class:empty={!seconds} class:current={today && hour === currentHour}
             role="listitem" title={description(seconds, hour)}
             aria-label={description(seconds, hour)}>
          <span class="hour-bar" style:height={barHeight(seconds)}></span>
        </div>
      {/each}
    </div>
  </div>
  <div class="hour-axis" aria-hidden="true">
    {#each Array.from({ length: 24 }, (_, hour) => hour) as hour (hour)}
      <span>{axisHour(hour)}</span>
    {/each}
  </div>
</section>

<style>
.tracking-hours { display: grid; gap: .4rem; transition: opacity .15s ease; }
.tracking-hours.loading { opacity: .55; }
.hours-plot { display: grid; gap: .5rem; min-width: 0; }
.hours-summary {
  display: flex; flex-wrap: wrap; align-items: baseline; gap: .1rem .55rem;
  max-width: 100%;
}
.hours-summary-label {
  color: var(--muted); font-size: .84rem; line-height: 1.35;
  overflow-wrap: anywhere;
}
.hours-summary-total {
  color: var(--accent); font-size: 1.4rem; font-weight: var(--weight-bold);
  letter-spacing: -.03em; line-height: 1.1; font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.hours-summary-total.placeholder { color: var(--muted); }
.hours-chart {
  --hours-height: 5.5rem;
  display: grid; grid-template-columns: repeat(24, minmax(0, 1fr));
  align-items: end; gap: .17rem;
  height: var(--hours-height);
}
.hour { display: flex; align-items: flex-end; height: 100%; }
.hour-bar {
  display: block; width: 100%; min-height: 2px;
  border-radius: 3px 3px 0 0;
  background: color-mix(in srgb, var(--accent) 70%, var(--surface));
  transition: height .18s ease, background-color .15s ease;
}
.hour.current .hour-bar { background: var(--accent-hover); }
.hour.empty .hour-bar { background: var(--line); opacity: .65; }
.hour-axis {
  display: grid; grid-template-columns: repeat(24, minmax(0, 1fr));
  gap: .17rem; margin-top: .15rem; color: var(--muted);
  font-size: .62rem; font-weight: var(--weight-bold); text-align: center; line-height: 1;
  white-space: nowrap;
}
.hour-axis span:first-child { text-align: left; }

@media (max-width: 700px) {
    .hours-chart { --hours-height: 4.8rem; gap: .12rem; }
    .hour-axis { gap: .12rem; font-size: .56rem; }
}
</style>
