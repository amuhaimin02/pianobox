<script lang="ts">
  import type { Snippet } from 'svelte'

  interface Props {
    label: string
    variant?: 'ghost' | 'danger'
    disabled?: boolean
    pressed?: boolean
    class?: string
    onclick?: (event: MouseEvent) => void
    children?: Snippet
    [key: string]: unknown
  }

  let {
    label, variant = 'ghost', disabled = false, pressed, class: className = '',
    onclick, children, ...rest
  }: Props = $props()
</script>

<button type="button" class="icon-button{variant === 'ghost' ? '' : ' ' + variant}{className ? ' ' + className : ''}"
        aria-label={label} title={label} aria-pressed={pressed} disabled={disabled}
        {onclick} {...rest}>
  {@render children?.()}
</button>
