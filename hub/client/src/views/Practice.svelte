<script lang="ts">
  import AnimatedHeight from '../components/AnimatedHeight.svelte'
  import Card from '../components/Card.svelte'
  import TrackingCalendar from '../components/TrackingCalendar.svelte'
  import TrackingHours from '../components/TrackingHours.svelte'
  import { activityTime, activityTimeParts } from '../format'
  import { createResource, watchError } from '../state.svelte.ts'
  import type { ActivityDay, ActivityMonth, ActivitySummary } from '../types'

  const summary = createResource<ActivitySummary>('/tracking', 30000)
  let selectedDay = $state('')
  let month = $state('')
  $effect(() => {
    const value = summary.data
    if (!value) return
    if (!selectedDay) selectedDay = value.day
    if (!month) month = value.day.slice(0, 7)
  })
  $effect(() => {
    const value = month
    if (!value || selectedDay.startsWith(value)) return
    const today = summary.data?.day
    selectedDay = today?.startsWith(value) ? today : value + '-01'
  })
  const dayPath = $derived(selectedDay ? '/tracking/days/' + selectedDay : '')
  const monthPath = $derived(month ? '/tracking/months/' + month : '')
  const day = createResource<ActivityDay>(() => dayPath)
  const monthData = createResource<ActivityMonth>(() => monthPath)
  watchError(() => summary.error || day.error || monthData.error)
  const todaySeconds = $derived(summary.data?.today_seconds ?? 0)
  const active = $derived(summary.data?.active)

  const emptyHours = Array.from({ length: 24 }, () => 0)
  // Keep the last day and month visible while a new one loads so the layout keeps its size.
  let lastDay = $state.raw<ActivityDay>()
  let lastMonth = $state.raw<ActivityMonth>()
  $effect(() => {
    if (day.data) lastDay = day.data
  })
  $effect(() => {
    if (monthData.data) lastMonth = monthData.data
  })
  const shownDay = $derived(day.data ?? lastDay)
  const shownMonth = $derived(monthData.data ?? lastMonth)
  const dayLoading = $derived(day.loading && !day.data)
  const monthLoading = $derived(monthData.loading && !monthData.data)
  const calendarError = $derived(
    Boolean((monthData.error || summary.error) && !monthData.data))
  const shownHours = $derived(shownDay?.hours ?? emptyHours)
  const shownLabel = $derived(shownDay?.label ?? 'the selected day')
  const shownToday = $derived(Boolean(shownDay?.is_today))
  const sessions = $derived(shownDay?.sessions ?? [])
  const dayDescription = $derived.by(() => {
    const value = shownDay
    if (value) return value.is_today ? 'Today' : value.label
    return day.error ? 'Practice time unavailable' : 'Loading practice time…'
  })

  function shiftMonth(delta: number) {
    if (!month) return
    const [year, number] = month.split('-').map(Number)
    const shifted = new Date(Date.UTC(year, number - 1 + delta, 1))
    month = shifted.getUTCFullYear() + '-'
      + String(shifted.getUTCMonth() + 1).padStart(2, '0')
  }

  function selectDay(value: string) {
    selectedDay = value
  }
</script>

<section class="page page-split tracking-page">
  <aside class="page-side tracking-side">
    <Card class="tracking-today stack" title="Today">
      <p class="tracking-total">
        {#if summary.data}
          {#each activityTimeParts(todaySeconds) as part}
            <span class="tracking-total-part">{part.value}<span class="tracking-total-unit">{part.unit}</span></span>
          {/each}
        {:else}—{/if}
      </p>
      <p class="tracking-note">
        {#if active}
          Started at {active.start}
        {:else if !summary.data}
          {summary.error ? 'Practice time isn’t available right now.' : 'Loading today’s practice…'}
        {:else}
          Time practiced today
        {/if}
      </p>
    </Card>

    {#if shownDay || !summary.error}
      <Card class={'tracking-day stack' + (dayLoading ? ' loading' : '')}
            title="Time by hour"
            aria-busy={dayLoading ? 'true' : undefined}>
        <TrackingHours hours={shownHours} label={shownLabel} today={shownToday}
                       loading={dayLoading} summaryLabel={dayDescription}
                       total={shownDay?.seconds} />
        <AnimatedHeight>
        {#if sessions.length}
          <ul class="tracking-sessions">
            {#each sessions as session (session.started)}
              <li class="tracking-session">
                <span class="tracking-session-time">
                  {session.start}–{session.running ? 'Now' : session.end}
                </span>
                {#if session.running}<span class="tracking-running">In progress</span>{/if}
                <span class="tracking-session-duration">{activityTime(session.seconds)}</span>
              </li>
            {/each}
          </ul>
        {:else if shownDay}
          <p class="tracking-empty">No practice on this day.</p>
        {/if}
        </AnimatedHeight>
      </Card>
    {/if}
  </aside>

  <div class="page-main">
    <Card class="tracking-calendar-card">
      <TrackingCalendar month={shownMonth} selected={selectedDay}
                        loading={monthLoading} error={calendarError}
                        onprevious={() => shiftMonth(-1)} onnext={() => shiftMonth(1)}
                        onselect={selectDay} />
    </Card>
  </div>
</section>

<style>
.tracking-page { gap: 1.2rem; }
.tracking-side { display: grid; gap: 1.2rem; min-width: 0; align-content: start; }
:global(.tracking-today) {
  gap: .35rem;
  padding: clamp(1.2rem, 4vw, 2rem);
}
.tracking-total {
  color: var(--accent); font-size: clamp(2.8rem, 8vw, 4.6rem); font-weight: var(--weight-bold);
  letter-spacing: -.065em; line-height: 1; font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.tracking-total-part { white-space: nowrap; }
.tracking-total-part + .tracking-total-part { margin-inline-start: .22em; }
.tracking-total-unit {
  margin-inline-start: .12em; font-size: .64em; font-weight: var(--weight-bold);
  letter-spacing: -.01em;
}
.tracking-note { color: var(--muted); font-size: .9rem; line-height: 1.45; min-height: 1.3em; }

:global(.tracking-day) { gap: 1rem; }

.tracking-sessions {
  display: grid; gap: 0; padding: 0; margin: 0; list-style: none;
  transition: opacity .15s ease;
}
.tracking-session {
  display: flex; flex-wrap: wrap; align-items: baseline; gap: .3rem .65rem;
  padding-block: .5rem; font-variant-numeric: tabular-nums;
}
.tracking-session-time { font-weight: var(--weight-bold); }
.tracking-session-duration { margin-inline-start: auto; color: var(--muted); }
.tracking-running {
  color: var(--green); font-size: .76rem; font-weight: var(--weight-bold);
  letter-spacing: .06em; text-transform: uppercase;
}
.tracking-empty { color: var(--muted); font-size: .9rem; transition: opacity .15s ease; }
:global(.tracking-day.loading) .tracking-sessions,
:global(.tracking-day.loading) .tracking-empty { opacity: .55; }

@media (max-width: 700px) {
    .tracking-total { font-size: clamp(2.8rem, 14vw, 4rem); }
}
</style>
