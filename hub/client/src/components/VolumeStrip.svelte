<script lang="ts">
  import type { Snippet } from 'svelte'
  import Card from './Card.svelte'
  import VolumeField from './VolumeField.svelte'
  import type { Volumes } from '../types'

  type Source = 'live' | 'track' | 'recording' | 'metronome' | 'bluetooth'

  interface Props {
    source: Source
    children?: Snippet
  }

  let { source, children }: Props = $props()
  const sources: Record<Source, { key: keyof Volumes; label: string; section?: string }> = {
    live: { key: 'live_instrument', label: 'Live play volume', section: 'Live play' },
    track: { key: 'track', label: 'Track volume' },
    recording: { key: 'recording_playback', label: 'Recording playback volume' },
    metronome: { key: 'metronome', label: 'Metronome volume' },
    bluetooth: { key: 'bluetooth_audio', label: 'Bluetooth audio volume' },
  }
  const config = $derived(sources[source])
  const label = $derived(config.label)
</script>

<Card class="stack volume-strip" aria-label={config.section ?? label}>
  <VolumeField label={label} volumeKey={config.key} />
  {@render children?.()}
</Card>
