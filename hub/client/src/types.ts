export type Kind = 'instrument' | 'preset' | ''
export interface Selection { kind: Kind; id: number }
export interface AuthStatus { required: boolean; authenticated: boolean }
export interface RecordingPeaks extends TrackPeaks { duration: number }
export interface Output { id: string; name: string; hdmi?: boolean }
export interface TrackPlayback {
  id: string; session?: string; pending: string; playing: boolean; paused: boolean; loaded: boolean
  loading: boolean; position: number; duration: number; speed: number
  a: number | null; b: number | null; error: string
}
export type SoundPreview =
  | { selection: Selection }
  | { sample: { library: string; path: string; gain_db?: number; octave_shift?: number } }
export interface SoundPreviewStatus { session: string; loading: boolean; playing: boolean; error: string }
export interface Recorder {
  id: string; state: 'idle' | 'saving' | 'recording'; duration: number; events: number
  error: string; auto_record?: { events: number; seconds: number }
}
export interface RecordingPlayback {
  id: string; session?: string; loading: boolean; playing: boolean; paused?: boolean; finished: boolean
  position: number; duration: number; a?: number | null; b?: number | null; error: string
}
export interface HeldKey { key: number; velocity: number }
export interface GeneralSettings { keyboard: boolean; chords: boolean; cues: boolean }
export interface SetupState { complete: boolean }
export interface PowerSettings { sleep_minutes: number }
export interface SystemInfo {
  version: string; hostname: string; model: string; os: string; kernel: string
  uptime: number; addresses: string[]; control: boolean
}
export interface Volumes {
  master: number; live_instrument: number; recording_playback: number
  track: number; metronome: number; bluetooth_audio: number
}
export interface PitchSettings { transpose: number; octave_shift: number }
export interface ActivitySession {
  started: number; ended: number; seconds: number; start: string; end: string
  running: boolean
}
export interface ActivityActive {
  started: number; elapsed: number; start: string
}
export interface ActivitySummary {
  now: number; day: string; today_seconds: number; active: ActivityActive | null
}
export interface ActivityDay {
  day: string; label: string; is_today: boolean; seconds: number
  sessions: ActivitySession[]; hours: number[]
}
export interface ActivityMonthDay {
  day: string; dom: number; weekday: number; seconds: number
  sessions: number; is_today: boolean
}
export interface ActivityMonth {
  month: string; label: string; first_weekday: number; today: string
  days: ActivityMonthDay[]
}
export interface Status {
  available: boolean; message?: string; error?: string; midi_input?: string; midi?: string
  output?: string; volumes: Volumes; pitch?: PitchSettings; general?: GeneralSettings
  setup?: SetupState
  sleeping?: boolean
  revisions?: Record<string, number>
  active: number; active_kind: Kind; pending: number; pending_kind: Kind
  busy?: boolean; waiting?: boolean; metronome: boolean; metronome_beat?: number
  metronome_phase?: number; metronome_bpm?: number; metronome_beats?: number
  xruns?: number; engine_age?: number; buffer?: number; periods?: number
  outputs: Output[]; inputs?: string[]; track?: TrackPlayback
  bluetooth?: { streaming?: boolean; device?: string; message?: string }
  recorder?: Recorder; recording_playback?: RecordingPlayback; sound_preview?: SoundPreviewStatus
}
export interface Instrument {
  id: number; name: string; library: string; path: string; gain_db: number; octave_shift: number
}
export type SlotName = 'upper1' | 'upper2' | 'lower'
export interface Slot { instrument: number; gain_db: number; octave_shift: number; instrument_name?: string }
export interface Preset {
  id: number; name: string; split: number; slots: Partial<Record<SlotName, Slot>>
}
export interface Library {
  id: string; name: string; instruments: number; playable: number; invalid: number
}
export interface SampleEntry { path: string; error?: string | null }
export interface Job {
  id: string; status: string; name: string; size: number; received: number; message?: string
}
export interface SuggestGain { id: string; status: string; message?: string; result?: string | null }
export interface Track { id: string; name: string; duration: number; size: number }
export interface TrackPeaks { peaks: string; per_second: number }
export type TrackLoopMode = 'off' | 'one' | 'all'
export interface TrackSettings { loop: TrackLoopMode; shuffle: boolean }
export interface RecordingSettings { loop: TrackLoopMode }
export interface Recording {
  id: string; name: string; duration: number; size: number; events: number; created: number
  bpm: number; beats: number
  selection_kind: Kind; selection_id: number; selection_name: string
  selection_available: boolean; sound: string
}
export interface RecordingDownload {
  id: string; name: string; format: 'wav' | 'mp3'; status: string; message: string
  progress: number; size: number; ready: boolean
}
export interface Trigger { kind: 'key' | 'pedal'; value: number }
