<script lang="ts">
  import { cubicOut } from 'svelte/easing'
  import { fly } from 'svelte/transition'
  import PitchStrip from '../components/PitchStrip.svelte'
  import { MOTION, motion } from '../motion.ts'
  import VolumeStrip from '../components/VolumeStrip.svelte'
  import Instruments from './live/Instruments.svelte'
  import Presets from './live/Presets.svelte'
  import Samples from './live/Samples.svelte'
  import { soundTab } from './live/tabs'
  import { router } from '../router.svelte.ts'

  const current = $derived(soundTab(router.query.tab))
</script>

<section class="page page-split live-page">
  <aside class="page-side">
    <VolumeStrip source="live">
      <PitchStrip />
    </VolumeStrip>
  </aside>
  <div class="page-main">
    {#key current}
      <div in:fly={{ y: 6, duration: motion(MOTION.panel), easing: cubicOut }}>
        {#if current === 'instruments'}
          <Instruments />
        {:else if current === 'samples'}
          <Samples />
        {:else}
          <Presets />
        {/if}
      </div>
    {/key}
  </div>
</section>
