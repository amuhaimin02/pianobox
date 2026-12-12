import { randomUUID } from 'node:crypto'

const now = () => Date.now() / 1000
const pad = value => String(value).padStart(2, '0')
const silence = (seconds) => {
  const rate = 44100
  const data = Buffer.alloc(rate * 2 * 2 * seconds)
  const buffer = Buffer.alloc(44 + data.length)
  buffer.write('RIFF', 0)
  buffer.writeUInt32LE(36 + data.length, 4)
  buffer.write('WAVE', 8)
  buffer.write('fmt ', 12)
  buffer.writeUInt32LE(16, 16)
  buffer.writeUInt16LE(1, 20)
  buffer.writeUInt16LE(2, 22)
  buffer.writeUInt32LE(rate, 24)
  buffer.writeUInt32LE(rate * 4, 28)
  buffer.writeUInt16LE(4, 32)
  buffer.writeUInt16LE(16, 34)
  buffer.write('data', 36)
  buffer.writeUInt32LE(data.length, 40)
  return buffer
}
const silentWav = () => silence(1)
const silentMp3 = () => {
  const frame = Buffer.alloc(417)
  frame.set([0xff, 0xfb, 0x90, 0x64])
  return Buffer.concat(Array.from({ length: 39 }, () => frame))
}
const silentMidi = () => Buffer.from([
  0x4d, 0x54, 0x68, 0x64, 0, 0, 0, 6, 0, 0, 0, 1, 0x03, 0xc0,
  0x4d, 0x54, 0x72, 0x6b, 0, 0, 0, 11,
  0, 0xff, 0x51, 0x03, 0x07, 0xa1, 0x20,
  0, 0xff, 0x2f, 0x00,
])
const downloadName = (name, format) => {
  const keep = String(name).replace(/[^a-z0-9 .-_()]/gi, '_').trim().replace(/^[ .]+|[ .]+$/g, '')
  return (keep || 'Recording') + '.' + format
}
const dayKey = date => date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate())
const clock = seconds => new Date(seconds * 1000)
  .toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: true })
const output = [{ id: 'usb', name: 'USB Audio DAC' }, { id: 'hdmi', name: 'HDMI output', hdmi: true }]
const inputs = ['Yamaha P-125', 'USB MIDI Interface']
const emptyTrack = () => ({
  id: '', pending: '', playing: false, paused: false, loaded: false,
  loading: false, position: 0, duration: 0, speed: 1, a: null, b: null, error: '',
})
const curve = () => [[32, 38], [64, 72], [96, 104]]
const volume = (prefix, label) => [1, -1].map(sign => ({
  id: `${prefix}_${sign > 0 ? 'plus_5' : 'minus_5'}`,
  label: `${label} ${sign > 0 ? '+' : '-'}5%`,
}))
const signed = (prefix, label, amounts, unit = '', extra = {}) =>
  amounts.flatMap(amount => [1, -1].map(sign => ({
    id: `${prefix}_${sign > 0 ? 'plus' : 'minus'}_${String(amount).replace('.', '')}`,
    label: `${label} ${sign > 0 ? '+' : '-'}${amount}${unit}`,
    ...extra,
  })))
const acts = [
  ...volume('master_volume', 'Master volume'),
  ...volume('live_instrument_volume', 'Live play volume'),
  ...volume('track_volume', 'Track volume'),
  ...volume('recording_playback_volume', 'Recording playback volume'),
  ...volume('metronome_volume', 'Metronome volume'),
  ...volume('bluetooth_audio_volume', 'Bluetooth audio volume'),
  ...Array.from({ length: 8 }, (_, index) => ({
    id: `preset_${index + 1}`, label: `Preset ${index + 1}`, preset: index + 1,
  })),
  { id: 'preset_next', label: 'Next preset' },
  { id: 'preset_previous', label: 'Previous preset' },
  { id: 'metronome_toggle', label: 'Metronome on/off' },
  { id: 'metronome_tap', label: 'Metronome tap tempo' },
  ...signed('metronome_tempo', 'Metronome tempo', [2, 5], ' BPM'),
  { id: 'metronome_tempo_reset', label: 'Reset metronome tempo' },
  { id: 'metronome_beats_plus_1', label: 'Metronome beats +1' },
  { id: 'metronome_beats_minus_1', label: 'Metronome beats -1' },
  { id: 'metronome_beats_reset', label: 'Reset metronome beats' },
  { id: 'metronome_sound_plus_1', label: 'Metronome next click sound' },
  { id: 'metronome_sound_minus_1', label: 'Metronome previous click sound' },
  { id: 'metronome_sound_reset', label: 'Reset metronome click sound' },
  { id: 'track_play_pause', label: 'Play or pause track' },
  { id: 'track_stop', label: 'Stop track' },
  { id: 'track_restart', label: 'Restart track' },
  { id: 'track_next', label: 'Next track' },
  { id: 'track_previous', label: 'Previous track' },
  ...signed('track_seek', 'Skip in track', [2, 5], ' s'),
  ...signed('track_speed', 'Track speed', [0.05, 0.1], '×'),
  { id: 'track_speed_reset', label: 'Reset track speed' },
  { id: 'track_loop', label: 'Cycle track loop' },
  { id: 'track_repeat_a', label: 'Set track repeat A' },
  { id: 'track_repeat_b', label: 'Set track repeat B' },
  { id: 'track_repeat_clear', label: 'Clear track repeat A–B' },
  { id: 'track_shuffle', label: 'Track shuffle on/off' },
  { id: 'recording_toggle', label: 'Start or stop recording' },
  { id: 'recording_play_pause', label: 'Play or pause recording' },
  { id: 'recording_stop', label: 'Stop recording playback' },
  ...signed('recording_seek', 'Skip in recording', [2, 5], ' s'),
  { id: 'recording_jump_to_start', label: 'Go to recording start' },
  { id: 'recording_jump_to_end', label: 'Go to recording end' },
  { id: 'auto_record_play', label: 'Preview auto-record' },
  { id: 'auto_record_save', label: 'Save auto-record' },
  ...signed('transpose', 'Transpose', [1]),
  { id: 'transpose_reset', label: 'Reset transpose' },
  ...signed('octave_shift', 'Octave shift', [1]),
  { id: 'octave_shift_reset', label: 'Reset octave shift' },
  { id: 'bluetooth_power', label: 'Bluetooth on/off' },
  { id: 'bluetooth_pair', label: 'Start or stop Bluetooth pairing' },
  { id: 'bluetooth_disconnect', label: 'Disconnect Bluetooth device' },
  { id: 'bluetooth_play_pause', label: 'Play or pause Bluetooth device' },
  { id: 'bluetooth_next', label: 'Next track on Bluetooth device' },
  { id: 'bluetooth_previous', label: 'Previous track on Bluetooth device' },
  { id: 'bluetooth_rewind', label: 'Rewind Bluetooth playback' },
  { id: 'bluetooth_fast_forward', label: 'Fast forward Bluetooth playback' },
  { id: 'panic', label: 'Clear stuck notes' },
]
const pedals = [{ cc: 64, name: 'Sustain pedal' }, { cc: 66, name: 'Sostenuto pedal' }, { cc: 67, name: 'Soft pedal' }]

export function demoApi() {
  const streams = new Map()
  const pin = process.env.PIANOBOX_PIN || ''
  const sessions = new Map()
  const sessionSeconds = 7 * 24 * 60 * 60
  let keys = [60, 64, 67, 71].map(key => ({ key, velocity: 105 }))

  function cookieValue(request, name) {
    const header = request.headers.cookie
    if (!header) return ''
    for (const part of header.split(';')) {
      const index = part.indexOf('=')
      if (index < 0 || part.slice(0, index).trim() !== name) continue
      return decodeURIComponent(part.slice(index + 1).trim())
    }
    return ''
  }

  function sessionValid(request) {
    if (!pin) return true
    const token = cookieValue(request, 'pianobox_session')
    const expires = sessions.get(token)
    if (!expires) return false
    if (expires <= now()) {
      sessions.delete(token)
      return false
    }
    return true
  }

  function reply(response, status, data, headers = {}) {
    response.writeHead(status, {
      'Content-Type': 'application/json', 'Cache-Control': 'no-store', ...headers,
    })
    response.end(JSON.stringify(data))
  }

  function authCookie(token) {
    return `pianobox_session=${encodeURIComponent(token)}; Path=/; Max-Age=${sessionSeconds}; HttpOnly; SameSite=Strict`
  }
  let selection = { kind: 'instrument', id: 1 }
  const instrumentCatalogue = [
    ['Concert Grand', 'grand'], ['Bright Grand', 'grand'], ['Mellow Grand', 'grand'],
    ['Studio Upright', 'studio'], ['Felt Piano', 'studio'], ['Honky Tonk Upright', 'studio'],
    ['Electric Piano', 'electric'], ['Rhodes Mk I', 'electric'], ['Wurlitzer 200A', 'electric'],
    ['Warm Strings', 'strings'], ['Cello Ensemble', 'strings'], ['Violin Section', 'strings'],
    ['Ambient Pad', 'pads'], ['Choir Pad', 'pads'], ['Glass Pad', 'pads'],
    ['Finger Bass', 'basses'], ['Upright Bass', 'basses'], ['Sub Bass', 'basses'],
    ['Vibraphone', 'mallets'], ['Glockenspiel', 'mallets'], ['Marimba', 'mallets'],
    ['Analog Lead', 'vintage'], ['Juno Strings', 'vintage'], ['Prophet Brass', 'vintage'],
    ['Hammered Dulcimer', 'world'], ['Sitar', 'world'], ['Kalimba', 'world'],
    ['Old Piano', 'archive'], ['Church Organ', 'archive'],
  ]
  let instruments = instrumentCatalogue.map(([name, library], index) => ({
    id: index + 1, name, library, path: name + '.sfz', gain_db: index % 4 === 3 ? -2 : 0, octave_shift: 0,
  }))
  const libraryCatalogue = [
    {
      id: 'grand', name: 'Grand Piano',
      extras: [
        'Concert Grand Close.sfz', 'Concert Grand Wide.sfz', 'Concert Grand Room.sfz',
        'Bright Grand Soft.sfz', 'Bright Grand Close.sfz', 'Mellow Grand Room.sfz',
        'Mellow Grand Wide.sfz', 'Felt Grand.sfz',
      ],
      invalid: ['Concert Grand Archive.sfz'],
    },
    {
      id: 'studio', name: 'Studio Keys',
      extras: ['Close Mic Upright.sfz', 'Felt Piano Soft.sfz', 'Honky Tonk Bright.sfz', 'Upright Room.sfz'],
    },
    {
      id: 'electric', name: 'Electric Pianos',
      extras: ['Rhodes Mk I Vintage.sfz', 'Wurlitzer Bark.sfz', 'FM Tines Soft.sfz'],
    },
    {
      id: 'strings', name: 'Orchestral Strings',
      extras: ['Cello Section.sfz', 'Violin Section Soft.sfz', 'String Quartet.sfz'],
    },
    {
      id: 'pads', name: 'Ambient Pads',
      extras: ['Slow Swell.sfz', 'Choir Ahh.sfz', 'Glass Bells.sfz'],
    },
    {
      id: 'basses', name: 'Bass & Keys',
      extras: ['Finger Bass Short.sfz', 'Sub Bass Clean.sfz'],
    },
    {
      id: 'mallets', name: 'Mallets & Bells',
      extras: ['Marimba Soft.sfz', 'Celesta.sfz'],
    },
    {
      id: 'vintage', name: 'Vintage Synths',
      extras: ['Juno Pad.sfz', 'Prophet Strings.sfz', 'Mini Lead.sfz'],
    },
    {
      id: 'world', name: 'World Instruments',
      extras: ['Kalimba Close.sfz', 'Koto Room.sfz'],
    },
    {
      id: 'archive', name: 'Archive Collection',
      extras: ['Tape Cellos.sfz', 'Church Organ Soft.sfz'],
    },
  ]
  let libraries = libraryCatalogue.map(library => ({
    id: library.id,
    name: library.name,
    entries: [
      ...instruments.filter(item => item.library === library.id).map(item => ({ path: item.path })),
      ...library.extras.map(path => ({ path })),
      ...(library.invalid ?? []).map(path => ({ path, error: 'This definition doesn’t contain any playable sounds.' })),
    ],
  }))
  const presetSeed = [
    ['Grand + Strings', 60, { upper1: [1, 0], upper2: [10, -8] }],
    ['Split Keys', 60, { upper1: [7, 0], lower: [4, -3] }],
    ['Cinematic Layers', 55, { upper1: [3, 0], upper2: [10, -6], lower: [28, -4] }],
    ['Felt & Cello', 55, { upper1: [5, 0], lower: [11, -2] }],
    ['Electric Duo', 60, { upper1: [8, 0], upper2: [9, -4] }],
    ['Ambient Dream', 60, { upper1: [13, 0], upper2: [14, -7] }],
    ['Vintage Split', 55, { upper1: [23, 0], lower: [18, -6] }],
    ['Bass & Bells', 48, { upper1: [19, 0], lower: [16, -5] }],
    ['World Colors', 60, { upper1: [25, 0], upper2: [26, -3] }],
    ['Rhodes Pad', 55, { upper1: [8, 0], upper2: [13, -8], lower: [17, -4] }],
    ['Grand Stack', 60, { upper1: [2, 0], upper2: [3, -5] }],
    ['Solo Strings', 55, { upper1: [12, 0], lower: [11, -4] }],
    ['Parlor Upright', 60, { upper1: [4, 0] }],
    ['Synth Layers', 60, { upper1: [22, -2], upper2: [23, -6] }],
    ['Organ & Choir', 60, { upper1: [29, 0], upper2: [14, -9] }],
    ['Marimba Split', 55, { upper1: [21, 0], lower: [16, -6] }],
  ]
  let presets = presetSeed.map(([name, split, slots], index) => ({
    id: 10 + index,
    name,
    split,
    slots: Object.fromEntries(Object.entries(slots).map(([slot, [instrument, gain_db]]) =>
      [slot, { instrument, gain_db, octave_shift: 0 }])),
  }))
  const trackSeed = [
    ['Slow blues in C', 212], ['Waltz in A minor', 160], ['Bossa nova in G', 194],
    ['Jazz ballad in F', 243], ['Autumn leaves', 214], ['Blue in green', 331],
    ['Cantaloupe shuffle', 202], ['Chameleon groove', 468], ['Chromatic warm-up', 94],
    ['City lights', 187], ['Coffee shop loop', 156], ['Dorian modal jam', 274],
    ['Fingerstyle étude', 138], ['Green onions', 165], ['Hymn in D', 201],
    ['Left-hand ostinato', 178], ['Minor swing', 193], ['Night drive', 288],
    ['Pentatonic run', 62], ['Rainy window', 245], ['Stride study', 154],
    ['Summertime', 236], ['Take five backing', 324], ['Walking bass in F', 208],
  ]
  let tracks = trackSeed.map(([name, duration], index) => ({
    id: 'track-' + index, name, duration, size: duration * 26000,
  }))
  let playbackSession = 0
  let track = { ...emptyTrack(), session: String(++playbackSession), id: tracks[0].id, duration: tracks[0].duration, loaded: true }
  let trackAt = 0
  let trackSpeed = 1
  const trackSettings = { loop: 'off', shuffle: false }
  let trackBag = []
  let trackHistory = []
  function shuffledIds(exclude) {
    const ids = tracks.map(item => item.id).filter(id => id !== exclude)
    for (let i = ids.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1))
      ;[ids[i], ids[j]] = [ids[j], ids[i]]
    }
    return ids
  }
  function resetDemoQueue(current) {
    trackHistory = []
    trackBag = trackSettings.shuffle ? shuffledIds(current) : []
  }
  function demoDrawNext(current) {
    if (trackSettings.shuffle) {
      if (!trackBag.length) {
        if (trackSettings.loop !== 'all') return null
        trackBag = shuffledIds(current)
        if (!trackBag.length) return current || null
      }
      const id = trackBag.shift()
      if (current) trackHistory.push(current)
      return id
    }
    const index = tracks.findIndex(item => item.id === current)
    let next = index + 1
    if (next >= tracks.length) {
      if (trackSettings.loop !== 'all') return null
      next = 0
    }
    return tracks[next]?.id ?? null
  }
  function demoTarget(direction, current) {
    if (direction > 0) {
      if (trackSettings.shuffle) {
        if (!current) { trackHistory = []; trackBag = shuffledIds('') }
        if (!trackBag.length) {
          if (trackSettings.loop !== 'all') {
            return trackSettings.loop === 'one' && tracks.length === 1 ? current || null : null
          }
          trackBag = shuffledIds(current)
          if (!trackBag.length) return current || null
        }
        const id = trackBag.shift()
        if (current) trackHistory.push(current)
        return id
      }
      return demoDrawNext(current)
    }
    if (trackSettings.shuffle) {
      while (trackHistory.length) {
        const id = trackHistory.pop()
        if (!tracks.some(item => item.id === id)) continue
        if (current && current !== id) trackBag.unshift(current)
        return id
      }
      return current || null
    }
    const index = tracks.findIndex(item => item.id === current)
    if (index > 0) return tracks[index - 1].id
    if (trackSettings.loop === 'all' && tracks.length) return tracks[tracks.length - 1].id
    return current || null
  }
  const peakCache = new Map()
  let recorderAt = 0
  let recorderId = ''
  let recordingPlayback
  let soundPreview = { session: '', at: 0 }
  let recordingAt = 0
  let recordingOffset = 0
  let recordingPaused = false
  let recordingMarks = { a: null, b: null }
  const recordingSettings = { loop: 'off' }
  let nextId = 100
  const gainJobs = new Map()
  const downloadJobs = new Map()
  const activitySessions = new Map()
  function newDownloadJob(item, format) {
    const job = {
      id: 'download-' + nextId++, name: item.name, format,
      status: 'running', message: 'Preparing ' + format.toUpperCase() + '…',
      progress: 0, size: 0, ready: false,
    }
    downloadJobs.set(job.id, job)
    const timer = setInterval(() => {
      job.progress = Math.min(100, job.progress + 12)
      if (job.progress >= 100) {
        clearInterval(timer)
        job.status = 'done'
        job.ready = true
        job.message = format.toUpperCase() + ' ready.'
      }
    }, 280)
    return { ...job }
  }
  function newGainJob(name, extra = {}) {
    const job = {
      id: 'gain-' + nextId++, kind: 'suggest_gain', status: 'running',
      name, message: 'Measuring loudness…', result: null, ...extra,
    }
    gainJobs.set(job.id, job)
    setTimeout(() => {
      job.status = 'done'
      job.message = 'Loudness check ready.'
      job.result = '-2.5'
    }, 1200)
    return { ...job }
  }
  const seedSession = (daysAgo, hour, minute, minutes) => {
    const date = new Date()
    date.setDate(date.getDate() - daysAgo)
    date.setHours(hour, minute, 0, 0)
    const started = date.getTime() / 1000
    const key = dayKey(date)
    if (!activitySessions.has(key)) activitySessions.set(key, [])
    activitySessions.get(key).push({ started, ended: started + minutes * 60 })
  }
  for (const [daysAgo, hour, minute, minutes] of [
    [0, 8, 15, 30], [0, 9, 5, 40], [0, 10, 5, 14], [0, 13, 25, 25],
    [0, 15, 10, 35], [0, 18, 40, 45], [0, 20, 15, 22],
  ]) seedSession(daysAgo, hour, minute, minutes)
  for (let daysAgo = 1; daysAgo <= 48; daysAgo++) {
    if (daysAgo % 7 === 0) continue
    seedSession(daysAgo, 7 + (daysAgo % 4), (daysAgo * 13) % 60, 12 + ((daysAgo * 7) % 52))
    if (daysAgo % 3 === 0) {
      seedSession(daysAgo, 14 + (daysAgo % 4), (daysAgo * 11) % 60, 12 + ((daysAgo * 5) % 40))
    }
  }
  const getSound = value => (value.kind === 'preset' ? presets : instruments).find(item => item.id === value.id)
  const newTake = (name, duration, sound = selection, created = now()) => ({
    id: 'take-' + nextId++, name, duration, created, size: Math.ceil(duration * 600),
    events: Math.ceil(duration * 6), bpm: metronome.bpm, beats: metronome.beats,
    selection_kind: sound.kind, selection_id: sound.id, selection_name: getSound(sound)?.name || 'Concert Grand',
    selection_available: true, sound: getSound(sound)?.name || 'Concert Grand',
    export: { id: '', ready: false, size: 0, status: '', progress: 0 },
  })
  function recordingEvents(take) {
    const events = []
    const step = 60 / Math.max(30, take.bpm || 120)
    const notes = [48, 52, 55, 59, 60, 64, 67, 72]
    for (let index = 0, moment = 0; moment < take.duration; index++, moment += step) {
      const note = notes[index % notes.length]
      events.push([Number(moment.toFixed(3)), 0x90, note, 62 + index * 7 % 52])
      events.push([Number((moment + step * .78).toFixed(3)), 0x80, note, 0])
    }
    return events
  }
  const metronome = { bpm: 120, beats: 4, sound: 1 }
  const metronomeSounds = [
    'Metronome Quartz', 'Can', 'Castanet', 'Chair', 'Clackhead', 'Clap',
    'Click Toy', 'Glass', 'Head Knock', 'Keyboard', 'Metal', 'Mouth Pop',
    'Music Stand', 'Practice Pad', 'Snap', 'Squeak', 'Stick', 'Tamb A',
    'Tamb B', 'Tamb C', 'Tamb D', 'Teeth', 'Tongue', 'Trash Can',
    'Party Whistle', 'Referee Whistle', 'Bell A', 'Bell B', 'Block A',
    'Block B', 'Block C', 'Block D', 'Block E', 'Block F', 'Block G',
    'Block H', 'Sine A', 'Sine B', 'Sine C', 'Sine D', 'Sine E', 'Sine F',
    'Square A', 'Square B', 'Square C', 'Square D', 'Square E', 'Tick A',
    'Tick B', 'Tick C', 'Tick D', 'Tick E', 'Tick F', 'Tick G', 'Tick H',
    'Weird A', 'Weird B', 'Weird C', 'Weird D', 'Weird E',
  ].map((label, index) => ({ value: index + 1, label }))
  let clicking = false
  let metronomeAt = 0
  const recordingSeed = [
    ['Evening session', 134, { kind: 'instrument', id: 1 }, .2],
    ['Arpeggio warm-up', 48, { kind: 'instrument', id: 1 }, 1.1],
    ['Upright take', 86, { kind: 'instrument', id: 4 }, 2.4],
    ['Rhodes sketch', 112, { kind: 'instrument', id: 8 }, 3.2],
    ['Ballad voicings', 204, { kind: 'preset', id: 10 }, 4.6],
    ['Blues licks in C', 73, { kind: 'instrument', id: 7 }, 5.3],
    ['Chopin prelude sketch', 268, { kind: 'instrument', id: 1 }, 6.8],
    ['Ambient interlude', 156, { kind: 'preset', id: 15 }, 8.2],
    ['Gospel progression', 127, { kind: 'instrument', id: 28 }, 9.7],
    ['Left hand only', 61, { kind: 'instrument', id: 4 }, 11.4],
    ['Morning improvisation', 182, { kind: 'preset', id: 12 }, 13.1],
    ['Nocturne take', 241, { kind: 'instrument', id: 3 }, 15.6],
    ['Pedal study', 95, { kind: 'instrument', id: 5 }, 17.8],
    ['Ravel excerpt', 188, { kind: 'instrument', id: 1 }, 20.2],
    ['Scale study', 44, { kind: 'instrument', id: 10 }, 23.5],
    ['Marimba groove', 79, { kind: 'preset', id: 25 }, 26.3],
    ['Summertime comping', 213, { kind: 'instrument', id: 7 }, 29.9],
    ['Tape piano test', 102, { kind: 'instrument', id: 28 }, 33.4],
    ['Two-hand coordination', 167, { kind: 'instrument', id: 6 }, 37.1],
    ['Sunday session', 302, { kind: 'preset', id: 17 }, 41.6],
  ]
  let recordings = recordingSeed.map(([name, duration, sound, daysAgo]) =>
    newTake(name, duration, sound, now() - daysAgo * 86400))
  recordings[1].export = {
    id: 'export-1', ready: true, size: Math.round(recordings[1].size * .94),
    status: 'ready', progress: 100,
  }
  recordings[4].export = {
    id: 'export-4', ready: false, size: 0, status: 'running', progress: 62,
    message: 'Preparing WAV…',
  }
  recordings[7].export = {
    id: 'export-7', ready: false, size: 0, status: 'failed', progress: 0,
    message: 'The WAV couldn’t be prepared. Check free space and try again.',
  }
  const volumes = { master: 70, live_instrument: 90, recording_playback: 80, track: 75, metronome: 70, bluetooth_audio: 70 }
  const pitch = { transpose: 0, octave_shift: 0 }
  const bt = {
    available: true, powered: true, pairing: false, pairing_seconds: 120, streaming: false,
    devices: [
      { id: 'sample-phone', name: 'Studio phone', connected: false },
      { id: 'living-room', name: 'Living room speaker', connected: true },
      { id: 'headphones', name: 'Audio-Technica ATH-M50', connected: false },
      { id: 'midi-bridge', name: 'WIDI Master', connected: false },
      { id: 'portable-dac', name: 'Portable DAC', connected: false },
      { id: 'kitchen-speaker', name: 'Kitchen speaker', connected: false },
    ],
    connected: { id: 'living-room', name: 'Living room speaker' },
    player: {
      status: 'playing', position_ms: 65000, repeat: 'off', shuffle: 'off',
      track: {
        title: 'Blue in Green', artist: 'Demo Trio', album: 'Rehearsal',
        genre: 'Jazz', duration_ms: 331000, number_of_tracks: 3, track_number: 1,
      },
    },
    message: '', adapter_name: 'PianoBox Audio',
    engine: { available: true, message: '' },
    midi: { available: true, pairing: false, connected: null, sending: false, message: '' },
  }
  const settings = {
    output: 'usb', midi_input: inputs[0], general: { keyboard: true, chords: true, cues: true },
    setup: { complete: true }, // Set false to preview first-run setup.
    performance: { buffer: 0, periods: 0, polyphony: 128 },
    power: { sleep_minutes: 0 },
    controls: {
      hotkey: [{ kind: 'key', value: 21 }],
      actions: {
        ...Object.fromEntries(acts.map(action => [action.id, []])),
        metronome_toggle: [{ kind: 'key', value: 108 }],
        preset_1: [{ kind: 'key', value: 104 }],
        track_play_pause: [{ kind: 'key', value: 106 }],
        track_stop: [{ kind: 'pedal', value: 67 }],
        track_next: [{ kind: 'key', value: 105 }],
        panic: [{ kind: 'key', value: 107 }],
      },
      pedal_functions: { 64: 'sustain', 66: 'sostenuto', 67: 'soft' },
    },
    velocity: { mode: 'split', white: curve(), black: [[32, 34], [64, 65], [96, 99]], bass_treble: 0 },
  }
  let samplePass = 0
  let sampleNotes = []

  const sessionsFor = key => activitySessions.get(key) || []
  const daySeconds = key => sessionsFor(key)
    .reduce((sum, session) => sum + Math.max(0, session.ended - session.started), 0)
  const currentDay = () => dayKey(new Date())

  function trackingSummary() {
    return { now: now(), day: currentDay(), today_seconds: daySeconds(currentDay()), active: null }
  }

  function trackingDay(key) {
    const rows = sessionsFor(key)
    const hours = Array(24).fill(0)
    const dayStart = new Date(key + 'T00:00:00').getTime() / 1000
    for (const session of rows) {
      for (let hour = 0; hour < 24; hour++) {
        const start = dayStart + hour * 3600
        const seconds = Math.min(session.ended, start + 3600) - Math.max(session.started, start)
        if (seconds > 0) hours[hour] += seconds
      }
    }
    const date = new Date(key + 'T12:00:00')
    return {
      day: key,
      label: date.toLocaleDateString('en', {
        weekday: 'short', day: 'numeric', month: 'long', year: 'numeric',
      }),
      is_today: key === currentDay(),
      seconds: daySeconds(key),
      sessions: rows.map(session => ({
        started: session.started, ended: session.ended, seconds: session.ended - session.started,
        start: clock(session.started), end: clock(session.ended), running: false,
      })),
      hours,
    }
  }

  function trackingMonth(month) {
    const [year, number] = month.split('-').map(Number)
    const first = new Date(year, number - 1, 1, 12)
    const count = new Date(year, number, 0).getDate()
    const today = currentDay()
    return {
      month,
      label: first.toLocaleDateString('en', { month: 'long', year: 'numeric' }),
      first_weekday: (first.getDay() + 6) % 7,
      today,
      days: Array.from({ length: count }, (_, index) => {
        const key = month + '-' + pad(index + 1)
        const date = new Date(key + 'T12:00:00')
        return {
          day: key, dom: index + 1, weekday: (date.getDay() + 6) % 7,
          seconds: daySeconds(key), sessions: sessionsFor(key).length, is_today: key === today,
        }
      }),
    }
  }

  function waveform(item) {
    const cached = peakCache.get(item.id)
    if (cached) return cached
    const perSecond = 20
    const count = Math.ceil(item.duration * perSecond)
    const values = new Uint8Array(count)
    const seed = Number(item.id.replace(/\D/g, '')) + 1
    for (let index = 0; index < count; index++) {
      const swell = Math.pow(Math.abs(Math.sin(index * .006 + seed)), 1.4)
      const beat = .35 + .65 * Math.abs(Math.sin(index * .17 + seed * 1.7))
      const noise = .75 + .25 * Math.abs(Math.sin(index * 1.31 + seed))
      values[index] = Math.round(255 * Math.min(1, .06 + .82 * swell * beat * noise))
    }
    let binary = ''
    for (let index = 0; index < values.length; index += 0x8000) {
      binary += String.fromCharCode(...values.subarray(index, index + 0x8000))
    }
    const result = { peaks: btoa(binary), per_second: perSecond }
    peakCache.set(item.id, result)
    return result
  }

  function metronomeSnapshot() {
    if (!clicking) return { metronome_beat: 0, metronome_phase: 0 }
    const beats = Math.max(0, (now() - metronomeAt) * metronome.bpm / 60)
    const whole = Math.floor(beats)
    return { metronome_beat: 1 + whole, metronome_phase: beats - whole }
  }

  function trackSnapshot() {
    let snapshot = { ...track, speed: trackSpeed }
    if (!track.playing) return snapshot
    let position = track.position + (now() - trackAt) * trackSpeed
    if (track.a !== null && track.b !== null && position >= track.b) {
      snapshot.position = track.a + (position - track.a) % (track.b - track.a)
      return snapshot
    }
    let guard = 0
    while (position >= snapshot.duration && snapshot.duration > 0 && guard++ < 100) {
      if (trackSettings.loop === 'one') {
        position %= snapshot.duration
        break
      }
      const nextId = demoDrawNext(snapshot.id)
      if (!nextId) {
        position = snapshot.duration
        snapshot.playing = false
        break
      }
      const over = position - snapshot.duration
      const item = tracks.find(entry => entry.id === nextId)
      if (!item) break
      track = {
        ...emptyTrack(), session: String(++playbackSession), id: item.id, speed: trackSpeed,
        playing: true, loaded: true, duration: item.duration, position: over,
      }
      trackAt = now()
      snapshot = { ...track, speed: trackSpeed }
      position = over
    }
    snapshot.position = position
    return snapshot
  }

  function startDemoRecording(id) {
    const item = recordings.find(take => take.id === id)
    if (!item) return false
    recordingPlayback = { id: item.id, session: String(++playbackSession), duration: item.duration, error: '', loading: false }
    recordingOffset = 0
    recordingAt = now()
    recordingPaused = false
    recordingMarks = { a: null, b: null }
    return true
  }

  function demoRecordingTarget(direction, current) {
    const index = recordings.findIndex(item => item.id === current)
    let next = (index < 0 ? (direction > 0 ? -1 : 0) : index) + direction
    if (next < 0) {
      if (recordingSettings.loop !== 'all')
        return direction < 0 && current && recordings.some(item => item.id === current) ? current : null
      next = recordings.length - 1
    } else if (next >= recordings.length) {
      if (recordingSettings.loop !== 'all')
        return recordingSettings.loop === 'one' && recordings.length === 1 ? current || null : null
      next = 0
    }
    return recordings[next]?.id ?? null
  }

  function playbackSnapshot() {
    if (!recordingPlayback) return undefined
    const elapsed = recordingPaused ? 0 : now() - recordingAt
    let position = Math.max(0, recordingOffset + elapsed)
    const { a, b } = recordingMarks
    if (a !== null && b !== null && b > a && position >= b) {
      position = a + (position - a) % (b - a)
      return {
        ...recordingPlayback, position, paused: recordingPaused, ...recordingMarks,
        playing: position < recordingPlayback.duration && !recordingPaused,
        finished: position >= recordingPlayback.duration,
      }
    }
    if (!recordingPaused) {
      let guard = 0
      while (position >= recordingPlayback.duration && recordingPlayback.duration > 0 && guard++ < 100) {
        if (recordingSettings.loop === 'one') {
          position %= recordingPlayback.duration
          break
        }
        if (recordingPlayback.id === 'auto_record') break
        const index = recordings.findIndex(item => item.id === recordingPlayback.id)
        let next = index + 1
        if (next >= recordings.length) {
          if (recordingSettings.loop !== 'all') break
          next = 0
        }
        const item = recordings[next]
        if (!item) break
        const over = position - recordingPlayback.duration
        recordingPlayback = { id: item.id, session: String(++playbackSession), duration: item.duration, error: '', loading: false }
        recordingOffset = over
        recordingAt = now()
        recordingMarks = { a: null, b: null }
        position = over
      }
    }
    position = Math.min(position, recordingPlayback.duration)
    return {
      ...recordingPlayback, position, paused: recordingPaused, ...recordingMarks,
      playing: position < recordingPlayback.duration && !recordingPaused,
      finished: position >= recordingPlayback.duration,
    }
  }

  function status() {
    return {
      available: true, active: selection.id, active_kind: selection.kind, pending: 0, pending_kind: '',
      inputs, outputs: output, midi_input: settings.midi_input, output: settings.output, xruns: 0,
      volumes, pitch, general: settings.general, setup: settings.setup, metronome: clicking,
      ...metronomeSnapshot(),
      track: trackSnapshot(), bluetooth: { streaming: bt.streaming },
      recorder: {
        id: recorderId, state: recorderAt ? 'recording' : 'idle', duration: recorderAt ? now() - recorderAt : 0,
        events: recorderAt ? Math.floor((now() - recorderAt) * 6) : 0,
        error: '', auto_record: { events: 720, seconds: 120 },
      },
      recording_playback: playbackSnapshot(),
      sound_preview: soundPreview.session ? {
        session: soundPreview.session,
        loading: now() - soundPreview.at < 0.6,
        playing: now() - soundPreview.at >= 0.6 && now() - soundPreview.at < 5.8,
        error: '',
      } : { session: '', loading: false, playing: false, error: '' },
    }
  }

  function send(stream, name, data) {
    stream.write('event: ' + name + '\ndata: ' + JSON.stringify(data) + '\n\n')
  }

  function changed(keysChanged = false) {
    for (const [stream, wantsKeys] of streams) {
      send(stream, 'status', status())
      if (wantsKeys && keysChanged && (settings.general.keyboard || settings.general.chords)) send(stream, 'keys', { keys })
    }
  }

  function libraryPayload(summary = false) {
    return { libraries: libraries.map(library => {
      const { entries, ...metadata } = library
      const playable = entries.filter(entry => !entry.error).length
      return {
        ...metadata, ...(summary ? {} : { entries }), playable, invalid: entries.length - playable,
        instruments: instruments.filter(item => item.library === library.id).length,
      }
    }) }
  }

  function presetsPayload() {
    return presets.map(item => ({
      ...item, slots: Object.fromEntries(Object.entries(item.slots).filter(([, slot]) => slot?.instrument).map(([id, slot]) =>
        [id, { ...slot, instrument_name: instruments.find(sound => sound.id === slot.instrument)?.name } ])),
    }))
  }

  function get(path, query) {
    if (path === '/status') return status()
    if (path.startsWith('/suggest_gains/')) {
      const job = gainJobs.get(path.split('/').at(-1))
      if (job) return { ...job }
    }
    if (path === '/live/summary') return { tracks: tracks.length, recordings: recordings.length, selection }
    if (path === '/instruments') return {
      instruments, suggest_gains: {}, usage: Object.fromEntries(instruments.map(item => [item.id, presets
        .filter(preset => Object.values(preset.slots).some(slot => slot?.instrument === item.id)).map(preset => preset.name)])),
    }
    if (path === '/libraries') return libraryPayload(query?.get('summary') === '1')
    const archive = path.match(/^\/libraries\/([^/]+)\/entries$/)
    if (archive) {
      const item = libraries.find(entry => entry.id === archive[1])
      if (item) return { entries: item.entries }
    }
    if (path === '/presets') return { presets: presetsPayload() }
    if (path === '/metronome') return {
      metronome, enabled: clicking, limits: { bpm: [30, 500], beats: [0, 12] }, sounds: metronomeSounds,
    }
    if (path === '/tracking') return trackingSummary()
    if (path.startsWith('/tracking/days/')) return trackingDay(path.split('/').at(-1))
    if (path.startsWith('/tracking/months/')) return trackingMonth(path.split('/').at(-1))
    if (path === '/bluetooth') return bt
    if (path === '/tracks') return { tracks, settings: trackSettings }
    const peak = path.match(/^\/tracks\/([^/]+)\/peaks$/)
    if (peak) {
      const item = tracks.find(entry => entry.id === peak[1])
      return item ? waveform(item) : { peaks: '', per_second: 20 }
    }
    if (path === '/recordings') return { recordings, settings: recordingSettings }
    const recordingPeak = path.match(/^\/recordings\/([^/]+)\/peaks$/)
    if (recordingPeak) {
      const item = recordingPeak[1] === 'auto-record'
        ? { id: 'auto-record-' + recordingPlayback?.session, duration: recordingPlayback?.duration ?? 120 }
        : recordings.find(take => take.id === recordingPeak[1])
      if (item) return { ...waveform(item), duration: item.duration }
    }
    if (path === '/recordings/auto-record/events') {
      return {
        events: recordingEvents({ duration: 60, bpm: metronome.bpm }), duration: 60,
      }
    }
    const downloadStatus = path.match(/^\/recordings\/downloads\/([^/]+)$/)
    if (downloadStatus) {
      const job = downloadJobs.get(downloadStatus[1])
      if (job) return { ...job }
    }
    const events = path.match(/^\/recordings\/([^/]+)\/events$/)
    if (events) {
      const item = recordings.find(take => take.id === events[1])
      if (item) return {
        events: recordingEvents(item), duration: item.duration,
        bpm: item.bpm, beats: item.beats,
      }
    }
    if (path === '/settings') return { settings }
    if (path === '/setup') return settings.setup
    if (path === '/system') return {
      version: '0.4.0', hostname: 'pianobox', model: 'Raspberry Pi 5 Model B Rev 1.0',
      os: 'Debian GNU/Linux 13 (trixie)', kernel: '6.12.34+rpt-rpi-2712',
      uptime: 13092, addresses: ['192.168.1.42', 'fe80::42:1ff:fe23:9b1a'],
      control: true,
    }
    if (path === '/settings/devices') return { output: settings.output, midi_input: settings.midi_input, inputs, outputs: output }
    if (path === '/settings/general') return settings.general
    if (path === '/settings/power') return { power: settings.power, sleep_minutes: [0, 15, 30, 60, 120] }
    if (path === '/settings/performance') return {
      performance: settings.performance, recommended: { buffer: 256, periods: 2 },
      resolved: { buffer: settings.performance.buffer || 256, periods: settings.performance.periods || 2 },
      buffers: [128, 256, 512, 1024], periods: [2, 3, 4], polyphonies: [64, 128, 192, 256],
    }
    if (path === '/settings/controls') return {
      controls: settings.controls, presets: presetsPayload(), actions: acts, pedals,
      functions: [['sustain', 'Sustain'], ['sostenuto', 'Sostenuto'], ['soft', 'Soft pedal'], ['none', 'None']],
    }
    if (path === '/settings/velocity') return settings.velocity
    if (path === '/volumes') return volumes
    if (path === '/pitch') return { pitch }
    if (path === '/jobs') return { jobs: [] }
    if (path === '/velocity') {
      const notesForSample = sampleNotes
      sampleNotes = []
      return { notes: notesForSample, pedals: [] }
    }
  }

  function controlTrack(action, data, method) {
    if (data.session !== undefined && data.session !== track.session) {
      throw new Error('The track changed.')
    }
    if (action === 'settings') {
      Object.assign(trackSettings, data)
      if ('shuffle' in data) resetDemoQueue(track.id)
    } else if (action === 'play') {
      const item = tracks.find(entry => entry.id === data.id)
      if (!item) return
      track = {
        ...emptyTrack(), session: String(++playbackSession), id: item.id, speed: trackSpeed, playing: true, loaded: true,
        duration: item.duration,
      }
      trackAt = now()
      resetDemoQueue(item.id)
    } else if (action === 'next' || action === 'previous') {
      const direction = action === 'next' ? 1 : -1
      const snap = trackSnapshot()
      if (direction < 0 && snap.loaded && snap.position > 3) {
        track = { ...snap, position: 0 }
        trackAt = now()
      } else {
        const target = demoTarget(direction, snap.id)
        if (!target) throw new Error(direction > 0 ? 'No next track.' : 'No previous track.')
        const item = tracks.find(entry => entry.id === target)
        if (!item) throw new Error(direction > 0 ? 'No next track.' : 'No previous track.')
        track = {
          ...emptyTrack(), session: String(++playbackSession), id: item.id, speed: trackSpeed,
          playing: true, loaded: true, duration: item.duration,
        }
        trackAt = now()
      }
    } else if (action === 'stop') {
      track = { ...emptyTrack(), speed: trackSpeed }
      trackBag = []
      trackHistory = []
    }
    else if (action === 'speed') {
      const started = trackSnapshot()
      trackSpeed = Math.min(2, Math.max(.5, Number(data.speed) || 1))
      track = { ...started, speed: trackSpeed }
      trackAt = now()
    } else if (action === 'pause') {
      track = { ...trackSnapshot(), playing: !data.paused, paused: data.paused }
      trackAt = now()
    } else if (action === 'seek') {
      track.position = data.position
      trackAt = now()
    } else if (action === 'marks') {
      track = { ...trackSnapshot(), a: data.a, b: data.b }
      trackAt = now()
    } else {
      const item = tracks.find(entry => entry.id === action)
      if (!item) return
      if (method === 'PATCH') item.name = data.name
      else if (method === 'DELETE') {
        tracks = tracks.filter(entry => entry !== item)
        if (track.id === action) track = emptyTrack()
      } else return
    }
    return { ok: true }
  }

  function controlTake(path, data, method) {
    if (data.session !== undefined && data.session !== recordingPlayback?.session) {
      throw new Error('The recording changed.')
    }
    const [action, subaction] = path.split('/').slice(2)
    const item = recordings.find(take => take.id === action)
    if (action === 'start') {
      recorderAt = now()
      recorderId = 'take-' + nextId++
      recordingPlayback = undefined
      recordingPaused = false
      recordingOffset = 0
      recordingMarks = { a: null, b: null }
    } else if (action === 'stop' || action === 'discard') {
      if (recorderAt && action === 'stop') {
        const take = newTake('Take ' + (recordings.length + 1),
                              Math.max(1, now() - recorderAt))
        take.id = recorderId
        recordings.unshift(take)
      }
      recorderAt = 0
      recorderId = ''
    } else if (action === 'stop-play') {
      recordingPlayback = undefined
      recordingPaused = false
      recordingOffset = 0
      recordingMarks = { a: null, b: null }
    } else if (action === 'settings' && method === 'PATCH') {
      if (data.loop) recordingSettings.loop = data.loop
      return { ok: true, settings: recordingSettings }
    } else if (action === 'next' || action === 'previous') {
      const direction = action === 'next' ? 1 : -1
      if (recordingPlayback?.id === 'auto_record')
        throw new Error(direction > 0 ? 'No next recording.' : 'No previous recording.')
      const snap = playbackSnapshot()
      if (direction < 0 && snap?.id && snap.position > 3) {
        recordingOffset = 0
        recordingAt = now()
        recordingMarks = { a: null, b: null }
      } else {
        const target = demoRecordingTarget(direction, snap?.id)
        if (!target || !startDemoRecording(target))
          throw new Error(direction > 0 ? 'No next recording.' : 'No previous recording.')
      }
    } else if (action === 'marks') {
      recordingMarks = { a: data.a ?? null, b: data.b ?? null }
    } else if (action === 'pause') {
      const snapshot = playbackSnapshot()
      if (!snapshot) return
      recordingOffset = snapshot.position
      recordingAt = now()
      recordingPaused = Boolean(data.paused)
    } else if (action === 'seek') {
      const snapshot = playbackSnapshot()
      if (!snapshot) return
      recordingOffset = Math.max(0, Math.min(snapshot.duration, Number(data.position) || 0))
      recordingAt = now()
    } else if (action === 'auto-record' && subaction === 'save') {
      const moment = new Date()
      const date = moment.toLocaleDateString('en-US', {
        month: 'short', day: 'numeric', year: 'numeric',
      })
      recordings.unshift(newTake('Auto-record - ' + date + ' - ' + clock(moment.getTime() / 1000), 120))
    } else if (action === 'auto-record' && subaction === 'play') {
      recordingPlayback = { id: 'auto_record', session: String(++playbackSession), duration: 120, error: '', loading: false }
      recordingOffset = 0
      recordingAt = now()
      recordingPaused = false
      recordingMarks = { a: null, b: null }
    } else if (item && subaction === 'downloads') {
      return newDownloadJob(item, data.format)
    } else if (item && subaction === 'trim') {
      const start = Math.max(0, Math.min(item.duration, Number(data.start) || 0))
      const end = Math.max(start, Math.min(item.duration, Number(data.end) || 0))
      if (end - start < 0.1) throw new Error('The trim range is too short.')
      const name = item.name + ' (trimmed)'
      let unique = name
      let index = 1
      while (recordings.some(take => take.name === unique)) {
        unique = name + ' (' + index++ + ')'
      }
      const copy = newTake(unique, end - start,
        { kind: item.selection_kind, id: item.selection_id }, now())
      recordings.unshift(copy)
      return { id: copy.id, name: copy.name, duration: copy.duration, events: copy.events }
    } else if (item && subaction === 'play') {
      recordingPlayback = { id: item.id, session: String(++playbackSession), duration: item.duration, error: '', loading: false }
      recordingOffset = 0
      recordingAt = now()
      recordingPaused = false
      recordingMarks = { a: null, b: null }
      return { ok: true, recording_playback: playbackSnapshot() }
    } else if (item && method === 'DELETE') {
      recordings = recordings.filter(take => take !== item)
      if (recordingPlayback?.id === action) recordingPlayback = undefined
    } else if (item && method === 'PATCH') {
      if (data.name) item.name = data.name
      if (data.selection) {
        item.selection_kind = data.selection.kind
        item.selection_id = data.selection.id
        item.sound = getSound(data.selection)?.name ?? item.sound
      }
    } else return
    return { ok: true }
  }

  function updateCatalogue(path, data, method) {
    const [, collection, id] = path.split('/')
    if (id && method === 'DELETE') {
      if (collection === 'instruments') instruments = instruments.filter(item => item.id !== Number(id))
      if (collection === 'presets') presets = presets.filter(item => item.id !== Number(id))
      if (collection === 'libraries') libraries = libraries.filter(item => item.id !== id)
    } else if (id && method === 'PATCH') {
      const list = collection === 'instruments' ? instruments : presets
      const item = list.find(entry => entry.id === Number(id))
      if (!item) return
      if (collection === 'presets' && data.slots) {
        for (const [slot, values] of Object.entries(data.slots)) {
          values.octave_shift ??= item.slots[slot]?.octave_shift ?? 0
        }
      }
      Object.assign(item, data)
    } else if (!id && method === 'POST') {
      if (collection === 'instruments') instruments.push({ id: nextId++, gain_db: 0, octave_shift: 0, ...data })
      else if (collection === 'presets') {
        for (const values of Object.values(data.slots)) values.octave_shift ??= 0
        presets.push({ id: nextId++, ...data })
      }
      else return
    } else return
    return { ok: true }
  }

  function update(path, data, method) {
    if (path === '/volumes') { Object.assign(volumes, data); return volumes }
    if (path === '/pitch') { Object.assign(pitch, data); return { pitch } }
    if (path === '/suggest_gains') {
      return newGainJob('Sample', { library: data.library, path: data.path })
    }
    const gain = path.match(/^\/instruments\/(\d+)\/suggest_gain$/)
    if (gain) {
      const item = instruments.find(entry => entry.id === Number(gain[1]))
      return newGainJob(item?.name ?? 'Instrument', { instrument: Number(gain[1]) })
    }
    if (path === '/panic') { keys = []; return { ok: true } }
    if (path === '/audio/wake') return { awake: true }
    if (path === '/setup') { Object.assign(settings.setup, data); return settings.setup }
    if (path === '/settings/power') {
      Object.assign(settings.power, data)
      return { power: settings.power, sleep_minutes: [0, 15, 30, 60, 120] }
    }
    if (path === '/system/restart' || path === '/system/reboot' || path === '/system/shutdown') {
      return { ok: true }
    }
    if (path === '/play') { selection = data; return { ok: true } }
    if (path === '/sound-preview') {
      soundPreview = { session: String(++playbackSession), at: now() }
      changed()
      return { ok: true, session: soundPreview.session }
    }
    if (path === '/sound-preview/stop') {
      if (data.session && data.session !== soundPreview.session) {
        throw new Error('This preview has ended. Try again.')
      }
      soundPreview = { session: '', at: 0 }
      changed()
      return { ok: true }
    }
    if (path === '/metronome') { Object.assign(metronome, data); return get(path) }
    if (path === '/metronome/play') {
      if (data.enabled && !clicking) metronomeAt = now()
      clicking = data.enabled
      return { enabled: clicking }
    }
    if (path === '/bluetooth/pair') { bt.pairing = true; return bt }
    if (path === '/bluetooth/cancel') { bt.pairing = false; return bt }
    if (path === '/bluetooth/power') {
      bt.powered = Boolean(data.enabled)
      bt.pairing = false
      if (!bt.powered) {
        bt.streaming = false
        bt.connected = null
        bt.player = null
        bt.devices.forEach(item => { item.connected = false })
      }
      return bt
    }
    if (path === '/bluetooth/disconnect') {
      const device = bt.devices.find(item => item.id === data.id)
      if (device) device.connected = false
      bt.connected = null
      bt.streaming = false
      bt.player = null
      return bt
    }
    if (path === '/bluetooth/forget') { bt.devices = bt.devices.filter(item => item.id !== data.id); return bt }
    if (path === '/bluetooth/player') {
      if (!bt.player) throw new Error('The connected device isn’t playing media, so it can’t be controlled.')
      const titles = ['Blue in Green', 'Take Five (demo)', 'Autumn Leaves (demo)']
      if (data.action === 'play-pause') {
        bt.player.status = bt.player.status === 'playing' ? 'paused' : 'playing'
      } else if (data.action === 'pause') bt.player.status = 'paused'
      else if (data.action === 'play') bt.player.status = 'playing'
      else if (data.action === 'stop') bt.player.status = 'stopped'
      else if (data.action === 'next' || data.action === 'previous') {
        const step = data.action === 'next' ? 1 : titles.length - 1
        const nextNumber = ((bt.player.track.track_number - 1 + step) % titles.length) + 1
        bt.player.track = { ...bt.player.track, title: titles[nextNumber - 1], track_number: nextNumber }
        bt.player.position_ms = 0
        bt.player.status = 'playing'
      } else if (data.action === 'fast-forward') bt.player.status = 'forward-seek'
      else if (data.action === 'rewind') bt.player.status = 'reverse-seek'
      return bt
    }
    if (path.startsWith('/tracks/')) return controlTrack(path.split('/').at(-1), data, method)
    if (path.startsWith('/recordings/')) return controlTake(path, data, method)
    const job = path.match(/^\/jobs\/([^/]+)$/)
    if (job && method === 'DELETE') {
      downloadJobs.delete(job[1])
      return { ok: true }
    }
    if (path.startsWith('/settings/')) {
      const key = path.split('/').at(-1)
      if (key === 'devices') Object.assign(settings, data)
      else if (Object.hasOwn(settings, key)) Object.assign(settings[key], data)
      return get(path)
    }
    if (path === '/velocity') {
      sampleNotes = []
      if (data.previewSamples) {
        const level = [36, 72, 104][samplePass++ % 3]
        sampleNotes = [60, 61, 62, 63, 64, 66, 65, 68, 67, 70].map((key, index) => ({ key, velocity: level + index - 4 }))
      }
      return { ok: true }
    }
    if (path === '/velocity-calibration') {
      if (data.color) return { [data.color]: curve() }
      return { white: curve(), black: curve() }
    }
    if (path === '/order') {
      const order = list => data.ids.map(id => list.find(item => item.id === id)).filter(Boolean)
      if (data.kind === 'instruments') instruments = order(instruments)
      if (data.kind === 'libraries') libraries = order(libraries)
      if (data.kind === 'presets') presets = order(presets)
      if (data.kind === 'tracks') tracks = order(tracks)
      return { ok: true }
    }
    if (/^\/(instruments|libraries|presets)(\/|$)/.test(path)) return updateCatalogue(path, data, method)
  }

  return async (request, response, next) => {
    const url = new URL(request.url, 'http://localhost')
    if (!url.pathname.startsWith('/api/')) return next()
    const path = url.pathname.slice(4)
    const authenticated = sessionValid(request)
    if (path === '/health') {
      reply(response, 200, { ok: true })
      return
    }
    if (path === '/auth/status') {
      reply(response, 200, { required: Boolean(pin), authenticated })
      return
    }
    if (path === '/auth/login') {
      if (request.method !== 'POST') {
        reply(response, 405, { error: 'Method not allowed.' })
        return
      }
      if (!pin) {
        reply(response, 400, { error: 'The Hub does not require a PIN.' })
        return
      }
      const chunks = []
      for await (const chunk of request) chunks.push(chunk)
      let data
      try {
        data = chunks.length ? JSON.parse(Buffer.concat(chunks).toString('utf8')) : {}
      } catch {
        reply(response, 400, { error: 'That request couldn’t be understood. Refresh the page and try again.' })
        return
      }
      if (!data || typeof data.pin !== 'string' || !data.pin) {
        reply(response, 400, { error: 'Enter the Hub PIN.' })
        return
      }
      if (data.pin !== pin) {
        reply(response, 403, { error: 'That PIN is not correct.' })
        return
      }
      const token = randomUUID()
      sessions.set(token, now() + sessionSeconds)
      reply(response, 200, { ok: true }, { 'Set-Cookie': authCookie(token) })
      return
    }
    if (path === '/auth/logout') {
      if (request.method !== 'POST') {
        reply(response, 405, { error: 'Method not allowed.' })
        return
      }
      sessions.delete(cookieValue(request, 'pianobox_session'))
      reply(response, 200, { ok: true },
            { 'Set-Cookie': 'pianobox_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict' })
      return
    }
    if (!authenticated) {
      reply(response, 401, { error: 'Enter the Hub PIN to continue.' })
      return
    }
    if (path === '/events') {
      response.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store' })
      const wantsKeys = url.searchParams.get('keys') !== '0'
      streams.set(response, wantsKeys)
      send(response, 'status', status())
      if (wantsKeys && (settings.general.keyboard || settings.general.chords)) send(response, 'keys', { keys })
      const heartbeat = setInterval(() => send(response, 'status', status()), 8000)
      response.on('close', () => { clearInterval(heartbeat); streams.delete(response) })
      return
    }
    let result
    let statusCode = 200
    try {
      if (request.method === 'GET') {
        const midi = path.match(/^\/recordings\/([^/]+)\/midi$/)
        if (midi) {
          const item = recordings.find(take => take.id === midi[1])
          if (!item) {
            response.writeHead(404, {
              'Content-Type': 'application/json', 'Cache-Control': 'no-store',
            })
            response.end(JSON.stringify({ error: 'This recording no longer exists.' }))
            return
          }
          const body = silentMidi()
          response.writeHead(200, {
            'Content-Type': 'audio/midi',
            'Content-Disposition': 'attachment; filename="' + downloadName(item.name, 'mid') + '"',
            'Content-Length': body.length,
            'Cache-Control': 'no-store',
          })
          response.end(body)
          return
        }
        const file = path.match(/^\/recordings\/downloads\/([^/]+)\/file$/)
        if (file) {
          const job = downloadJobs.get(file[1])
          if (!job) {
            statusCode = 404
            result = { error: 'This download no longer exists.' }
          } else if (!job.ready) {
            statusCode = 409
            result = { error: 'The download isn’t ready yet.' }
          } else {
            const body = job.format === 'mp3' ? silentMp3() : silentWav()
            response.writeHead(200, {
              'Content-Type': job.format === 'mp3' ? 'audio/mpeg' : 'audio/wav',
              'Content-Disposition': 'attachment; filename="' + downloadName(job.name, job.format) + '"',
              'Content-Length': body.length,
              'Cache-Control': 'no-store',
            })
            response.end(body)
            return
          }
        } else result = get(path, url.searchParams)
      } else if (!/^\/(uploads|downloads)\b/.test(path)) {
        const chunks = []
        for await (const chunk of request) chunks.push(chunk)
        const data = chunks.length ? JSON.parse(Buffer.concat(chunks).toString('utf8')) : {}
        result = update(path, data, request.method)
        if (result) changed(path === '/panic')
      }
      if (result === undefined) {
        statusCode = 501
        result = { error: 'This action needs the Hub to be connected.' }
      }
    } catch (error) {
      statusCode = 400
      result = { error: error instanceof Error ? error.message : 'The preview couldn’t apply this change.' }
    }
    response.writeHead(statusCode, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' })
    response.end(JSON.stringify(result))
  }
}
