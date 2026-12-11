import { mount } from 'svelte'
import '@fontsource-variable/geist'
import Root from './Root.svelte'
import { initKeepScreen } from './keepScreen.svelte.ts'
import { initTheme } from './theme.svelte.ts'
import './app.css'

initTheme()
initKeepScreen()
mount(Root, { target: document.getElementById('app')! })
