import { mount } from 'svelte'
import '@fontsource-variable/geist'
import Root from './Root.svelte'
import { initTheme } from './theme.svelte.ts'
import './app.css'

initTheme()
mount(Root, { target: document.getElementById('app')! })
