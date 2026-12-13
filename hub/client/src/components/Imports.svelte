<script lang="ts">
  import { onMount } from 'svelte'
  import { cubicIn, cubicOut } from 'svelte/easing'
  import { fade, slide } from 'svelte/transition'
  import { MOTION, motion } from '../motion.ts'
  import { Download, Upload, X } from '@lucide/svelte'
  import DialogActions from './DialogActions.svelte'
  import FileField from './FileField.svelte'
  import IconButton from './IconButton.svelte'
  import Modal from './Modal.svelte'
  import {
    createResource, inform, invalidateImports, problem, request, watchError, write,
  } from '../state.svelte.ts'
  import { jobProgressLabel } from '../copy.ts'
  import { transferProgress } from '../format.ts'
  import type { Job } from '../types'

  interface Props {
    kind: 'library' | 'track'
    open?: boolean
  }

  let { kind, open = $bindable(false) }: Props = $props()
  const id = $props.id()
  const fileTabId = id + '-file-tab'
  const urlTabId = id + '-url-tab'
  const filePanelId = id + '-file-panel'
  const urlPanelId = id + '-url-panel'
  const urlHelpId = id + '-url-help'
  const trackAccept = [
    '.mp3', '.wav', '.flac', '.ogg', '.oga', '.opus', '.aiff', '.aif', '.aifc',
    '.au', '.snd', '.caf', '.w64', '.rf64', '.m4a', '.m4b', '.mp4', '.aac',
    '.alac', '.wma', '.webm', '.mka', '.wv', '.ape', '.tta', '.dsf', '.dff',
    '.ac3', '.eac3', '.dts', '.amr', '.mp1', '.mp2', '.mpg', '.mpeg',
  ].join(',')
  const archiveAccept = [
    '.zip', '.rar', '.7z', '.tar', '.tar.gz', '.tgz', '.gz', '.tar.bz',
    '.tbz', '.tar.bz2', '.tbz2', '.bz2', '.tar.xz', '.txz', '.xz',
    '.tar.zst', '.tzst', '.zst',
    '.tar.lz4', '.lz4', '.tar.lz', '.lz', '.cpio',
  ].join(',')
  let fileTab: HTMLButtonElement | undefined = $state()
  let urlTab: HTMLButtonElement | undefined = $state()
  let source = $state<'file' | 'url'>('file')
  let file = $state<File>()
  let url = $state('')
  let uploaded = $state(0)
  let busy = $state(false)
  const jobs = createResource<{ jobs: Job[] }>(() => '/jobs?kind=' + kind)
  watchError(() => jobs.error)
  const chunkSize = 4 * 1024 * 1024
  let controller: AbortController | undefined
  let upload: string | undefined

  function abort() {
    controller?.abort()
    if (upload) {
      const current = upload
      upload = undefined
      void fetch('/api/jobs/' + current, { method: 'DELETE', keepalive: true }).catch(() => {})
    }
  }

  onMount(() => {
    window.addEventListener('pagehide', abort)
    return () => {
      window.removeEventListener('pagehide', abort)
      abort()
    }
  })

  function chooseSource(value: 'file' | 'url', focus = false) {
    if (busy) return
    source = value
    if (focus) (value === 'file' ? fileTab : urlTab)?.focus()
  }

  function tabKey(event: KeyboardEvent) {
    if (busy) return
    let next: 'file' | 'url' | undefined
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      next = source === 'file' ? 'url' : 'file'
    } else if (event.key === 'Home') next = 'file'
    else if (event.key === 'End') next = 'url'
    if (!next) return
    event.preventDefault()
    chooseSource(next, true)
  }

  async function submit() {
    busy = true
    uploaded = 0
    try {
      if (source === 'url') {
        await write('/downloads', { url, kind })
        url = ''
        inform('Download started.')
      } else {
        if (!file) {
          inform('Choose a file first.', true)
          return
        }
        const selected = file
        const signal = (controller = new AbortController()).signal
        const job = await write<{ id: string }>('/uploads', {
          kind, name: selected.name, size: selected.size,
        })
        upload = job.id
        signal.throwIfAborted()
        for (let offset = 0; offset < selected.size;) {
          const end = Math.min(selected.size, offset + chunkSize)
          const result = await request<{ received: number }>('/uploads/' + job.id, {
            method: 'PUT', headers: { 'Upload-Offset': String(offset), 'Content-Type': 'application/octet-stream' },
            body: selected.slice(offset, end), signal,
          })
          offset = result.received
          uploaded = offset
        }
        upload = undefined
        file = undefined
        inform(kind === 'track' ? 'Upload complete.' : 'Upload complete. The sample archive is being prepared.')
      }
      open = false
    } catch (failure) {
      if (controller?.signal.aborted) inform('Upload canceled.', true)
      else problem(failure)
      abort()
    } finally {
      controller = undefined
      busy = false
      invalidateImports()
      void jobs.refresh()
    }
  }

  async function cancel(job: Job) {
    try {
      await write('/jobs/' + job.id, {}, 'DELETE')
      invalidateImports()
    } catch (failure) {
      problem(failure)
    }
  }

</script>

{#if jobs.data?.jobs.length}
  <section class="progress-container" aria-label="Active imports"
           in:slide={{ duration: motion(220), easing: cubicOut }}
           out:slide={{ duration: motion(180), easing: cubicIn }}>
    <ul class="imports-list">
      {#each jobs.data.jobs as job (job.id)}
        <li class="import">
          <div class="row-body">
            <strong>{job.name}</strong>
            <small class:error={job.status === 'failed'}>{jobProgressLabel(job)}</small>
            {#if job.size > 0 && ['uploading', 'downloading'].includes(job.status)}
              <progress max={job.size} value={Math.min(job.size, job.received)}
                        aria-label={job.name + ' progress'}></progress>
            {/if}
          </div>
          <IconButton label={(job.status === 'failed' ? 'Dismiss ' : 'Cancel ') + job.name}
                      onclick={() => cancel(job)}>
            <X aria-hidden="true" />
          </IconButton>
        </li>
      {/each}
    </ul>
  </section>
{/if}

<Modal bind:open title={kind === 'track' ? 'Add track' : 'Add sample archive'} {busy}>
  <form class="stack" onsubmit={(event) => { event.preventDefault(); void submit() }}>
    <div class="dialog-tabs" role="tablist" aria-label="Add source" tabindex="-1" onkeydown={tabKey}>
      <button id={fileTabId} bind:this={fileTab} type="button" role="tab"
              aria-selected={source === 'file'} aria-controls={filePanelId}
              tabindex={source === 'file' ? 0 : -1} disabled={busy}
              onclick={() => chooseSource('file')}>Upload file</button>
      <button id={urlTabId} bind:this={urlTab} type="button" role="tab"
              aria-selected={source === 'url'} aria-controls={urlPanelId}
              tabindex={source === 'url' ? 0 : -1} disabled={busy}
              onclick={() => chooseSource('url')}>From a link</button>
    </div>
    {#if source === 'file'}
      <div id={filePanelId} class="stack" role="tabpanel" aria-labelledby={fileTabId}
           in:fade={{ duration: motion(MOTION.panel) }}>
        <FileField bind:file
                   label={kind === 'track' ? 'Audio file' : 'Archive file'}
                   accept={kind === 'track' ? trackAccept : archiveAccept}
                   disabled={busy} />
        {#if kind === 'track'}
          <p class="card-note">MP3, WAV, FLAC, OGG/Opus, AIFF, and other common formats such as M4A/AAC. Tracks can be up to 250 MB and 30 minutes.</p>
        {:else}
          <p class="card-note">Use a ZIP, RAR, 7z, or TAR archive (optionally compressed) of SFZ instruments. It can’t be password-protected.</p>
        {/if}
        <small>If an upload stops, start it again.</small>
        {#if busy && file}
          <div class="stack progress-container"
               in:slide={{ duration: motion(220), easing: cubicOut }}
               out:slide={{ duration: motion(180), easing: cubicIn }}>
            <small>Uploading {transferProgress(uploaded, file.size)}</small>
            <progress max={file.size} value={uploaded} aria-label="Upload progress"></progress>
          </div>
        {/if}
      </div>
    {:else}
      <div id={urlPanelId} class="stack" role="tabpanel" aria-labelledby={urlTabId}
           in:fade={{ duration: motion(MOTION.panel) }}>
        <label>{kind === 'track' ? 'Link to the audio file' : 'Link to the sample archive'}<input bind:value={url} type="url" maxlength="2048" required disabled={busy} aria-describedby={urlHelpId}></label>
        <p class="card-note" id={urlHelpId}>Downloads the file directly from this link. Paste a direct file link, not a web page.</p>
      </div>
    {/if}
    <DialogActions>
      {#if busy && source === 'file'}
        <button type="button" onclick={abort}>
          <X class="button-icon" aria-hidden="true" />
          Cancel
        </button>
      {/if}
      <button class="primary" disabled={busy || (source === 'file' && !file)}>
        {#if source === 'file'}
          <Upload class="button-icon" aria-hidden="true" />
        {:else}
          <Download class="button-icon" aria-hidden="true" />
        {/if}
        {source === 'file' ? 'Upload' : 'Download'}
      </button>
    </DialogActions>
  </form>
</Modal>

<style>
.imports-list {
  display: grid; gap: 1rem;
  margin: 0; padding: 0; list-style: none;
}
.import {
  display: flex; align-items: center; gap: .5rem;
  min-width: 0;
}
.import + .import {
  padding-top: 1rem;
  border-top: 1px solid var(--line);
}
</style>

