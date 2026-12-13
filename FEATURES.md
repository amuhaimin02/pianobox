# PianoBox features and terminology

PianoBox turns a dedicated Linux box into a headless SFZ instrument.
Connect a USB MIDI keyboard and a stereo audio output, then open the **Hub**
from a phone, tablet, or desktop on the same network. The Hub is the only
interface. It serves a Svelte app and a REST API from one port. The native audio
engine runs sfizz through JACK at 48 kHz with a fixed limiter.

The box owns the active sound, settings, playback, and activity data. Playing,
backing tracks, the metronome, and practice time can continue with the browser
closed. An optional **Hub PIN** set by the installer gates the Hub; use it on a
trusted LAN. The PIN is a convenience gate, not Internet security. The Linux
installer prepares the box; the Hub's Setup guide chooses audio and MIDI devices
and adds the first sound.

This document is the detailed reference: what each feature does, the canonical
names used in the Hub, and — in the last three sections — the technical
requirements, installation behaviour, on-box data, and troubleshooting. For a
short introduction, the reference machines, and install commands, see
[README.md](README.md).

## Access

The installer can require a **Hub PIN** of 4–8 digits. When it is set, the Hub
opens on a sign-in screen and its data and controls are unavailable until the
PIN is accepted.
A successful sign-in is kept in a server-side session and an HttpOnly browser
cookie for seven days, so reloading or reopening the Hub does not ask again.
**Settings → System → Log out** ends that browser's session. The PIN is set or
changed only by `install.sh --pin`; `--no-pin` removes it, and the Hub has no
PIN setting of its own. Changing the PIN signs out existing browsers. Without a
PIN, the Hub opens directly.

## Setup guide

A fresh install opens the **Setup guide** on the first Hub visit. It checks the
audio output and MIDI input, imports a sample archive and adds the first
instrument, then offers a keyboard test when a MIDI input is selected. Without
one, the last step links to Devices instead of the test. **Finish setup** and **Skip setup** both
mark the guide complete. **Settings → Setup guide** opens it again without
changing saved device or sound choices. Because setup state lives in the Hub
database, a database without that state shows the guide once.

## Home and Live play

**Home** shows the active instrument or preset by name and a status dot for
audio readiness. **Change sound** opens Live play. An 88-key keyboard shows
held physical notes. Chord recognition shows inversions, extended chords, and
an alternate reading when available. Recognized chords appear immediately,
whether replacing **No chord** or another chord. Held notes that form no
recognized chord — including the notes left while a chord is released one
by one — leave the last recognized chord displayed unchanged. Only
releasing every note fades it out: over 800 ms, the chord fades out during
the first half and **No chord** fades in during the second. Pressing notes
mid-fade cancels the fade at once, restoring the last chord unless the
notes form a new recognized chord. Fades respect reduced-motion
preferences (an instant change).

Home tiles show metronome tempo, track and recording counts or playback time,
Bluetooth playback time (or the connected device), and today's practice time. The Recordings tile
blinks red during capture. The top-bar **Volume** panel on every page offers
master volume, active source controls for live play, tracks, metronome, and
Bluetooth audio, and **Clear stuck notes** (MIDI panic). Recording playback
volume is on the Recordings page.

Live play has three tabs.

| Tab | Features and terminology |
| --- | --- |
| **Samples** | A **sample archive** is an imported bundle of audio samples and SFZ definitions. The API calls it a library (`/api/libraries`, upload job `kind: "library"`). Import a ZIP, RAR, 7z, or TAR archive (optionally compressed) that isn’t password-protected by upload or HTTP(S) download. Browse the sample definitions by path. An available row opens **Add instrument** with that definition selected. Used rows are marked, and invalid rows open their validation error. A file that another definition pulls in with `#include` and that fails on its own is a support file, not a definition, so it isn’t listed; the including definition carries its sounds. |
| **Instruments** | An **instrument** is one SFZ definition plus a display name, pre-gain, and octave shift. The editor labels the definition field **Sample**. Create, edit, and select instruments. Each instrument row names its sample archive as a subtitle. **Suggest** beside the pre-gain value (the `suggest_gain` job) measures the sound and applies the correction to the slider, including when creating an instrument. It matches loudness but keeps the loudest measured peak, including a full-velocity note, 1 dB below the fixed limiter ceiling, so the limiter rarely works on normal playing. Bright timbres get an extra trim: a spectral centroid above 1.6 kHz subtracts 0.007 dB per Hz, up to 8 dB, because K-weighted loudness underrates how loud they sound. The result depends only on the rendered sample, so repeated suggestions are identical. The job also stores the measurement report, which `/api/suggest_gains/<job>` returns as `details` beside the slider value in `result`. A sample archive in use by an instrument and an instrument in use by a preset are protected from removal. |
| **Presets** | A **preset** combines up to three slots. **Upper 1** (`upper1`) is required. **Upper 2** (`upper2`) layers with it. **Lower** (`lower`) plays keys below the split point. Without Lower, the upper slots span the keyboard. Slot tabs hold the instrument, relative volume, and octave shift. **Split point** sits below the tabs and accepts a physical piano key or a choice from the key list. |

The persisted **selection** is the active instrument or preset, represented by
`{kind, id}`. The valid kinds are `instrument` and `preset`, with
`{kind: "", id: 0}` for an empty selection. The first instrument becomes active
automatically. Subsequent sound switches wait for keys and pedals to be
released, with separate waiting and preparing messages.

The Live play volume card also holds **Octave shift** (−3 to +3 octaves) and
**Transpose** (−12 to +12 semitones), each with a reset when nonzero. They live
in the persisted `pitch` object as `transpose` and `octave_shift`. Live,
instrument, and preset-slot octave shifts add together. Split routing uses
the original key even when the sounding pitch shifts.

## Mixer and cues

On a fresh install, the installer sets and saves ALSA Master playback volume
at 100% on the default non-HDMI output when the card exposes that control.
Updates preserve the ALSA mixer setting.

Use **volume** for a 0–100 mixer control and **level** for a measurement such as
peak, true peak, or loudness. Each source volume is relative to master. The
engine squares the normalized 0–100 value to calculate gain. It mixes the
sources before the fixed limiter and applies master volume after it.

| Key in `volumes` | Signal | Default |
| --- | --- | --- |
| `master` | Final stereo output | 50 |
| `live_instrument` | Active instrument or preset, including incoming Bluetooth MIDI | 100 |
| `recording_playback` | Saved-take playback and Auto-record previews | 100 |
| `track` | Backing-track player | 100 |
| `metronome` | Metronome click | 100 |
| `bluetooth_audio` | Audio streamed from a paired device | 100 |

Use `gain_db` for the −20 to +20 dB adjustments on instruments and preset
slots. The Hub labels instrument gain **Pre-gain** and slot gain **Relative
volume**.

A **cue** is a short confirmation sound. Cues cover sound switches, MIDI
shortcuts, and selected Hub actions such as changing master or live play
volume, transposing, calibrating, changing track loop, recording loop, or shuffle, Bluetooth
actions, and clearing stuck notes. Other source volumes (recording playback, track,
metronome, and Bluetooth audio) change silently. Preset shortcuts use the info
cue immediately and the resulting switch adds no second cue. Failed sound or
track loads, failed shortcuts, and volume, transpose, or metronome steps already
at a limit use the error cue, unless the metronome is running. Slider bursts cue
once after settling.
Hub track and recording transport is silent. Starting or stopping the
metronome is silent, and no cue plays while the metronome is running so the
click is never interrupted.
**Settings → General** can turn off confirmation sounds (cues) independently of
the metronome click.

## Tracks

A **track** is a backing audio file. Upload MP3, WAV, FLAC, OGG/Opus, AIFF,
AU, CAF, or W64, or provide a direct HTTP(S) link. M4A/AAC, WMA, WebM, and
other common formats are converted to FLAC with ffmpeg during import. The
worker validates files before adding them. Tracks are streamed from storage
during playback. Each file can be up to 250 MB and 30 minutes.

- The transport plays or pauses, skips to the previous or next track, and
  skips two seconds back or forward. Previous restarts the current track when
  more than three seconds have played. The active track row also has a stop button. Drag the waveform to scrub beneath the fixed centre needle.
  Playback pauses during the drag and resumes at the chosen point if it was
  playing. The +/− buttons zoom the waveform, and double-click resets zoom.
  The playhead advances from the engine's audio clock and glides across small
  timing differences instead of jumping when a status update arrives.
- **Speed** covers 0.50×–2.00× in 0.05× steps in the Hub, with pitch preserved.
  Speed carries between tracks and resets to 1× on engine restart.
- The player advances through the ordered list. **Loop** is **Off**, **One**
  (repeat the current track), or **All** (repeat the whole list). **Shuffle**
  plays tracks in a shuffled order, each track once per pass; with Loop All a
  new shuffled pass starts when the previous one ends. Loop and Shuffle are
  stored in the track settings. Manual Next at the last track wraps only with
  Loop All, and Previous at the first track likewise. **Repeat A–B** repeats a marked
  passage in the current track and clears when stopped or switched.
- The list supports search by name, reorder, rename, and removal. Track volume
  lives in `volumes.track`.

## Recordings

A **recording** is a saved MIDI take. Capture preserves notes, pedals, pitch
bend, and aftertouch while excluding shortcut gestures. Takes are limited to
three hours or one million events and are trimmed at both ends. In the Hub,
**Stop** saves and starts playback once the take is indexed. **Discard
recording** stops and drops the take after confirmation.

- A take's saved instrument or preset plays independently of the live sound.
  Rename a take or reassign its sound in **Edit**. When a saved sound is missing,
  the take shows a warning and requires reassignment before playback or audio
  export. MIDI download remains available. The list search matches the take
  name and saved sound.
- The waveform shows MIDI note activity and supports pause-and-resume scrubbing.
  Pausing silences the take. Playback restores pedal and controller state when
  resuming or seeking, and retriggers notes held at the new position.
  The transport plays or pauses, skips to the previous or next take in the
  newest-first list, and skips two seconds back or forward. Previous restarts
  the current take when more than three seconds have played. Recorded notes
  capture the Live pitch changes. Takes that store original keys preserve
  split routing in replay and audio export.
- The player stops at the end of a take instead of advancing to the next
  one. **Loop** is **Off** (no loop) or **On** (repeat the current take when
  it ends), stored in the recording settings; there is no shuffle. Manual
  Previous and Next still move between takes, without wrapping: Next at
  the last take does nothing, and Previous at the first take restarts it.
  Auto-record previews are outside the list: previous/next are unavailable
  during a preview, and Loop On repeats the preview.
- **Trim** in the actions menu opens a waveform dialog. Mark a start and end at
  the playhead and preview the range as an A–B loop through the saved sound.
  Confirming creates a copy whose name ends in ` (trimmed)`, then `(trimmed) (1)`
  and so on when the name exists. The original is unchanged. A note already
  sounding at the new start is retriggered from zero; active notes, pedals, and
  pitch bend are released or normalised at the new end so the copy starts and
  stops cleanly. Preview needs the saved instrument or preset, while the copy
  itself does not.
- **Auto-record** keeps the **last two minutes** of playing in memory.
  **Preview** plays it with the current selection at Recording playback
  volume. **Save recording** creates a take named
  `Auto-record - <date> - <12-hour time>` (for example,
  `Auto-record - Dec 8, 2026 - 3:45 PM`); ordinary takes are named the same
  way with a `Recording -` prefix.
  The buffer resets when the engine restarts.
- **Download** offers **MIDI**, **WAV**, and **MP3**. MIDI exports directly;
  WAV and MP3 are prepared offline using the saved sound for takes up to two
  hours. The progress dialog stops preparation when closed. The audio file
  contains the take's instrument or preset, with its current sound settings
  and the limiter; the Hub's master and source volumes are not applied.
  Backing tracks and the metronome are excluded.

## Metronome

The metronome runs independently of the selected sound. The logarithmic slider,
stepper, and tap-tempo button cover 30–500 BPM. Choose from 60 click sounds in a
searchable **Sound** picker and set 0–16 beats per bar. Zero plays unaccented
clicks, one accents every click, and higher values accent the first beat of each
bar.

The **beat strip** outlines the current beat and uses a tall red bar for the
accent. At zero or one beat per bar, the outline pulses on each click. It
follows the engine's click phase and running tempo, including the output buffer
delay, so a status update corrects drift smoothly instead of resetting the
flash. Tempo, beats, click sound, and volume persist. The running click stops on
engine restart or reboot.

## Practice

**Practice** is the Hub name for automatic practice-time tracking; the API and
database still use `tracking` and `activity_sessions`. An **activity session**
is an automatic period of physical MIDI note activity. Short pauses count,
sessions under one minute are ignored, and five minutes of inactivity closes a
session. Each session is capped at four hours. Track playback, recording
playback, and input from a Bluetooth MIDI app do not count.

- Home shows today's time to the minute. The **Today** card shows time practiced
  today and the session start time while a session is in progress.
- The month calendar marks days with practice. Choose a **practice day** to
  see its session list and **Time by hour**, a 24-hour histogram with
  12-hour labels. The histogram distributes session seconds across local hours.
  A practice day is a calendar date (`YYYY-MM-DD`) in the box's time zone.
  Sessions crossing midnight contribute time to both days.
- Sessions are automatic. The `activity_sessions` table records `started`,
  `last_activity`, and `ended`, which is null while a session is open.

## Bluetooth

Bluetooth is an installer option. The Hub still opens the Bluetooth page when
support is unavailable, with the controls disabled.

- **PianoBox Audio** receives Bluetooth playback from a phone, tablet, or
  computer. It mixes with the other audio sources through its own volume
  control. The page offers power, a **Pair**/**Stop pairing**/**Disconnect**
  button (disconnecting asks for confirmation first), and a
  remembered device list with **Remove pairing**. Bluetooth audio is for
  playback and adds latency. Pairing is accepted only during the two-minute
  window started with **Pair**, or to renew a device that is already paired;
  there is nothing to confirm on the box. An older device that asks for a PIN
  during pairing uses `0000`.
- When the connected device reports its playback, the Bluetooth page shows
  the current track title, playback time, and a position slider, with **Previous**, **Rewind**, **Play/Pause**, **Fast forward**, and
  **Next** controls for that device's playback. These controls act on the
  phone, tablet, or computer — PianoBox's own tracks are controlled on the
  Tracks page. Availability depends on the connected device and app. When
  the device reports no track title (including Android's "Not Provided"
  placeholder when nothing is playing), the page shows **Nothing playing**
  instead of a title.
- **PianoBox MIDI** is the BLE MIDI service available while Bluetooth is on.
  It advertises as PianoBox MIDI whenever Bluetooth is on, including outside
  the pairing window, while the classic adapter name stays PianoBox Audio.
  A device list may therefore show both names for the same box: PianoBox
  Audio for music playback, PianoBox MIDI for a MIDI app. It is not started
  when Bluetooth support was disabled at install or when BlueZ has no
  Bluetooth adapter, so an unavailable adapter does not retry in the
  background. The two-minute pairing window covers both services. A MIDI app can
  receive physical USB piano keys and pedals, send MIDI to play the active
  sound, or use both directions. Local USB sound is muted while an app receives
  the piano's MIDI. Outbound MIDI uses the physical keys. App input uses the
  instrument and preset-slot shifts for the selected sound.

## Settings

| Page | Features and setting names |
| --- | --- |
| **Setup guide** | Reopens the first-run guide for audio, MIDI, first sound, and the keyboard test. Saved device and sound choices are kept. |
| **General** | Theme, separate Home keyboard and chord switches, confirmation sounds (cues), and **Power management**. Turning off both Home displays stops held-key updates to the browser. Power management holds **Sleep audio** (`power.sleep_minutes`, the idle audio sleep timeout) and **Keep screen on**, a preference stored only in this browser. |
| **Devices** | `output` is the selected audio device ID from `outputs`. PianoBox waits for a disconnected selected device. `midi_input` is the selected MIDI input label. `performance` stores audio buffer, buffering safety, and notes-at-once settings, shown inline on the card. Auto follows output capabilities with a fallback of 512 frames and three periods. Default polyphony is 32 on Raspberry Pi 4, Pi 400, and Compute Module 4, and 64 elsewhere. Output, buffer, or period changes restart the engine. Polyphony changes reload the active sound. The audio dropout (underrun) count resets when performance settings change. |
| **Controls** | `controls` holds hold-keys assignments, shortcut assignments, and pedal functions. There are no assignments by default. A shortcut can have multiple inputs, and each input belongs to one assignment. Hold the **Hold keys** inputs for note shortcuts. They still play normally, and the action key's note is suppressed during the gesture. Pedal shortcuts trigger directly. The three pedal inputs (CC67, CC66, CC64) can each be mapped to una corda, sostenuto, or sustain, or set to **None** so the pedal has no pedal function. A pedal set to None can still be used as a shortcut input. |
| **Calibration** | `velocity` stores the mode, separate white and black key curves, and the **Bass–treble response** amount. Drag the Soft, Medium, and Hard points or use **Auto-calibrate** to collect both colours over three rounds and review the averages before applying. Turning Calibration off bypasses the curves and the bass–treble adjustment while preserving both settings. |
| **System** | Version, computer name, model, OS, kernel, uptime, and clickable network addresses. When a Hub PIN is set, an **Access** card offers **Log out**. **Restart services**, **Restart computer**, and **Shut down computer** require confirmation. |

**Bass–treble response** is off at zero. Above zero it applies a gradual
adjustment from A0 to C8 after the white and black key curves, centred at
middle C. It acts most strongly on medium strikes and tapers at the soft and
hard ends. The physical key determines the response even when the sound is
transposed. The preview below the velocity curves shows the adjustment over
the keyboard for soft, medium, and hard touches as you move the slider.
Live playing, recording playback, Auto-record previews, and audio
exports use the current setting. Auto-calibrate and MIDI exports use the
original velocities.

Shortcut actions cover master and source volume, metronome on/off, tap tempo,
tempo, beats, and click sound steps with resets to their defaults, presets 1–8
and next/previous, transpose and octave shift steps and resets, track transport
(including previous/next)/speed and its reset/loop/shuffle/repeat, recording
transport (including go to start/end) and Auto-record, Bluetooth
power/pairing and Bluetooth playback (play or pause, next, previous, rewind,
fast forward), and clear stuck notes (MIDI panic). Positive and negative
steps are separately assignable. The shortcut list is flat: each action shows
only its name.

At audio startup, PianoBox queries the output device's buffer limits without
starting a test playback stream before JACK.
The installed engine starts JACK with realtime scheduling for ALSA playback.
The systemd unit grants a realtime priority limit of 20. The standalone
JACK dummy probe uses normal scheduling so it can run as an ordinary user.

**Idle audio sleep** is off by default. Choose 15 minutes, 30 minutes, 1 hour,
or 2 hours on **Settings → General → Power management**. After that long without notes, pedals,
track or recording playback, the metronome, Bluetooth audio, or a connected
Bluetooth MIDI app, the engine stops JACK and releases the audio interface so a
USB device can power down. A USB MIDI note or pedal, a new Bluetooth audio
stream, or a Hub action wakes it. The Hub shows an **Audio is sleeping** strip
with a **Wake** button. The first MIDI event that wakes the box may not sound.
A Bluetooth MIDI app cannot wake a sleeping box, so connect it before the timer
runs out or wake the box from the Hub. Sleeping clears the Auto-record buffer
and forgets the loaded track or recording position.

**Keep screen on** is off by default and is a preference of this browser on this
device only — it is not stored on the box, so it can differ between phones and
computers. While it is on and the Hub tab is visible, the Hub asks the browser
to keep the screen awake: with the Screen Wake Lock API where the browser
supports it, otherwise with a tiny silent looping video (the Hub is served over
plain HTTP on a LAN, where Wake Lock is unavailable). Hiding or closing the tab
releases it, and it is requested again when the Hub becomes visible; some
browsers, notably Safari, only grant it after a tap. Keeping the screen awake
uses more battery, and the phone's own settings and battery saver can still
turn the screen off.

## Shared Hub interactions and state

- A **searchable picker** is a single-choice dialog with a search field and
  compact, scrollable rows that wrap. The current choice is highlighted across
  the full row. It is used for long lists such as archives, sample definitions,
  instruments, saved sounds, devices, and shortcut actions. A picker opened
  from another dialog stacks above it.
- A **sound preview** plays a short fixed phrase through a candidate sound
  without changing the selection or saving anything: C4, E4, G4, and C5 as
  quarter notes at 150 BPM, then E4, G4, and C5 as a whole-note chord. If
  some of those pitches fall outside the sound's range (for example, most of
  the phrase on a bass sound), the phrase is transposed by octaves — down
  first, then up — to an octave the sound actually covers.
  Picker rows for samples, instruments, and saved sounds carry a play button
  on their trailing edge (failed samples have none); in the preset editor it
  previews the instrument picked for that slot on its own. Previews use the
  **Recording playback** volume, start by stopping any recording playback,
  and the button stops a preview that is playing.
- The **MIDI input picker** starts listening when opened and closes on an
  accepted input. It also offers a list. Preset split points accept keys only,
  and shortcut assignment also accepts pedals.
- Search fields stay visible even when a list is empty, and list searches show
  the unfiltered count. Presets match instrument names as well as their own
  names, and recordings also match saved sounds. Sample
  archives, instruments, presets, and tracks can be reordered by drag handle
  or Up/Down arrow keys. Handles stay visible and dim during a search or when
  there is only one item.
- Imports show percentage and transferred size, and support cancellation. The
  worker cleans up staged files on completion, failure, or cancellation.
  Loudness checks and audio downloads also report progress. Lists and cards show
  loading, empty, and failed-load states. Toasts report transient outcomes. Page,
  panel, dialog, menu, and toast changes fade and rise briefly (about a quarter
  second for pages) instead of snapping, cards glide to their new height when
  content replaces a loading, empty, or failed-load state, and list rows glide
  when reordered; with reduced motion turned on, changes are instant. A
  full-width status strip below the top bar appears only when needed: a slow
  startup, sound switching, audio offline, or a lost connection, with a
  **Devices** link when audio is unavailable. Ready audio shows no strip. Page
  cards keep only local, actionable messages.
- When a Hub PIN is set, the app shows a sign-in screen until the session
  cookie is valid. A `401` from any request returns to sign-in. The session
  lasts seven days; **Settings → System → Log out** ends it early.
- The Hub subscribes to `/api/events` for status, held keys, and changes.
  If the stream drops, it polls every 1.5 seconds while reconnecting and
  refreshes data when its revision changes. A
  disconnected Hub and an unavailable audio engine have separate states.
  The Hub can still store settings while the engine is unavailable.
- The **snapshot** is the Hub-published engine settings file at
  `/var/lib/pianobox/shared/engine.json`. The Hub publishes committed engine
  revisions from SQLite atomically, the worker retries pending revisions,
  and the engine picks up a replaced snapshot and receives commands over the
  control socket at `/run/pianobox-engine/control.sock`.

## System requirements and supported platforms (technical)

The summary for non-technical readers is in
[README.md](README.md#what-you-need); this section is the precise version.

### Tested on

| Device | Specification | Basis |
| --- | --- | --- |
| Dell Wyse 5070 | Intel Pentium Silver J5005 (4 cores @ 1.50 GHz), 4 GB RAM, 240 GB SSD, Debian 13 amd64, kernel 6.12 | Main development box; the baseline PianoBox is developed against. |
| Acer Aspire E5-575G laptop | Intel Core i5, 7th generation, run headless | Also tested as an everyday old laptop. |

These are known-good machines, not measured minimums. Nothing below this class
has been verified, and sample-library size — not PianoBox itself — is what
drives disk requirements (see [Running, data and troubleshooting](#running-data-and-troubleshooting-technical)).

A USB MIDI keyboard is the expected live input (Bluetooth MIDI from an app is
the optional alternative). The audio output is a stereo device the box can
drive: built-in analogue, USB, or HDMI output cards are all selectable in
**Settings → Devices**. A Raspberry Pi 5 with 8 GB is the intended ARM target;
it has no analogue audio jack, so it needs a USB audio interface.

### Operating systems

- **Tested:** 64-bit Debian 13 (`amd64`), the Dell Wyse 5070 baseline above.
- **Targeted, not yet verified:** Debian 12, Raspberry Pi OS 64-bit, and
  Ubuntu 24.04/26.04 LTS on `amd64` or `arm64`, all with systemd.
- **Unsupported:** non-systemd systems and minimal images, at install time and
  at runtime. The services are systemd units, and the Hub's restart, reboot,
  and power-off actions go through `systemctl`/polkit. An Internet connection
  is required to install and update, because the installer downloads packages
  and pinned build inputs.

### Base system assumed by the installer

Beyond the packages below, `install.sh` and the build scripts use tools they do
not install — they ship with the supported images:

`bash`, coreutils, findutils, `util-linux` (`flock`, `runuser`), systemd
(`systemctl`, `busctl`), `dpkg`/`apt`, the shadow user tools (`useradd`,
`groupadd`, `usermod`, `gpasswd`), `hostname`, `sed`, `awk`, `grep`, and `tar`.

The one exception is `software-properties-common` (`add-apt-repository`),
installed on demand by `install.sh` on Ubuntu when `x42-plugins` is missing
from the enabled repositories.

### Packages the installer installs

From `deploy/dependencies.sh`, apt-installed when missing:

- **Always:** `alsa-utils build-essential ca-certificates cmake curl ffmpeg
  gunicorn jackd2 lame libasound2-dev libglib2.0-dev libjack-jackd2-dev
  libjson-c-dev liblilv-dev libsndfile1-dev librubberband-dev pkg-config
  polkitd python3 python3-flask python3-libarchive-c x42-plugins xz-utils`.
- **With Bluetooth enabled:** `bluez bluez-alsa-utils
  libasound2-plugins python3-dbus python3-gi` (the last two run the Hub's
  Bluetooth control and the pairing agent). `libasound2-plugins` is Bluetooth-only: it
  provides the ALSA `type jack` PCM (`pianobox_bt`) that `bluealsa-aplay`
  writes to; the main engine path needs only the `libasound2` core library.
- **With mDNS enabled:** `avahi-daemon`.

See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for what these provide and
under what licences.

## Installation, updates and build cache (technical)

### Installer choices

`sudo ./install.sh` is idempotent: rerun it to update, and it stages the new
release, restarts the services, verifies `/api/health` and the JavaScript
entry point, and rolls back on failure. The first interactive install asks for:

- the Hub HTTP port (default 80), saved as `PIANOBOX_PORT`;
- Bluetooth (default on), saved as `PIANOBOX_BLUETOOTH`;
- mDNS (default on), saved as `PIANOBOX_MDNS`;
- an optional Hub PIN (default off), stored separately in `/etc/pianobox/pin`
  (mode 0600, owned by `pianobox-hub`; its presence enables the sign-in gate).

Port, Bluetooth, and mDNS choices are saved in `/etc/pianobox/install.conf`
and read by the Hub unit through `EnvironmentFile=`. Later runs reuse them
unless overridden (`--port PORT`, `--bluetooth`/`--no-bluetooth`,
`--mdns`/`--no-mdns`). `--new` forgets the saved choices and asks again,
keeping user data and the Hub PIN; an existing config missing a choice is
rejected until `--new` rewrites it. Changing the port means rerunning
`install.sh --port PORT` (or editing `install.conf`, then `daemon-reload` plus
an Avahi update) — not editing the unit, which grants only
`CAP_NET_BIND_SERVICE` so the unprivileged Hub can bind port 80.

`./deploy.sh user@host` (or `PIANOBOX_HOST`) copies this checkout to a running
box and runs the installer there; the same flags are passed through. It does
not assume the box is called `pianobox` or reachable as `<name>.local`. With
mDNS on, the installer publishes the box's hostname as `http://<hostname>.local`
over IPv4 only (Avahi `use-ipv6=no` and `publish-aaaa-on-ipv4=no`, so clients
do not stick to a stale IPv6 address) and prints the name Avahi is actually
publishing, which can differ from the hostname until Avahi restarts; it also
prints the LAN address to use instead.

On a fresh install only, the installer sets and saves the default non-HDMI
output's ALSA Master playback volume at 100% when the card exposes that
control. Updates preserve the mixer setting. The Hub's separate Master volume
starts at 50% (see [Mixer and cues](#mixer-and-cues)).

### Pinned build inputs and cache

The first build on a box is slow: it downloads and compiles pinned inputs, then
caches the results under `/var/cache/pianobox` for later installs.

- **sfizz 1.2.3** — release source tarball with a SHA-256 pinned in
  `deploy/build.sh`; built once per architecture/flags and reused.
- **Node 24.23.0** — pinned with per-architecture checksums in
  `deploy/build-client.sh`; used only to build the Hub client, not installed
  into the release.
- Cache keys include the project path, so moving the checkout rebuilds the
  native engine. Changing a pinned version means updating its checksum and
  expecting a cache rebuild. `VERSION` at the repository root is the PianoBox
  app version and is separate from the sfizz version.

## Running, data and troubleshooting (technical)

### Services

Three systemd services share one release symlink (`/opt/pianobox/current` →
`/opt/pianobox/releases/…`). The Hub and worker share one SQLite database;
the engine consumes only the published snapshot and the control socket.

| Unit | Entry point | Role |
| --- | --- | --- |
| `pianobox-hub.service` | `gunicorn wsgi:create_app()` | Serves the built Svelte SPA and REST API on the install-time port (default 80; 1 gthread worker × 4 threads) as user `pianobox-hub`. |
| `pianobox-engine.service` | `python3 -m runtime.engine_service` | Owns the private JACK server, launches the native `pianobox-engine`, and supervises the BLE MIDI bridge. |
| `pianobox-worker.service` | `python3 -m runtime.worker` | Runs queued imports/downloads/renders/gain suggestions, keyboard shortcuts, activity-session tracking, and recording indexing. |

Queued jobs run in lanes with reserved slots — one gain-suggestion
slot, two import/download slots, one render slot — so a long download
cannot starve a loudness check and vice versa; within a lane jobs stay
first-in-first-out. A watchdog thread expires any running job whose
heartbeat (touched by its progress updates) goes stale: it kills the
job's subprocess group and cancels the job, failing it permanently
after three attempts, and restarts the worker process if a job ignores
cancellation entirely. The message shown is "The operation stopped
responding and was stopped. Try again."

Bluetooth units (the pairing agent, the setup script) exist only when
Bluetooth was installed. Output, buffer, or period changes restart the engine; polyphony
changes reload the active sound; the metronome stops on engine restart or
reboot (its settings persist) and Auto-record resets on engine restart.

**Hub offline is not engine offline.** The Hub can run and persist settings
while audio is unavailable: `status.available` is then false, actions that need
the engine return 503, and selection changes may be saved with an "audio
offline" message.

### On-box paths

| Path | Purpose |
| --- | --- |
| `/opt/pianobox/current` | Symlink to the active release under `/opt/pianobox/releases/`. |
| `/var/lib/pianobox/private/hub.db` | SQLite state: settings, libraries, instruments, presets, jobs, tracks, recordings, activity sessions. |
| `/var/lib/pianobox/libraries` | Extracted sample archives (called "libraries" in the API/DB). |
| `/var/lib/pianobox/tracks`, `…/recordings` | Backing tracks and saved MIDI takes. |
| `/var/lib/pianobox/shared/engine.json` | Engine snapshot published by the Hub. |
| `/var/lib/pianobox/private/jobs`, `…/exports` | Upload staging and generated downloads. |
| `/run/pianobox-engine/` | `control.sock`, `runtime.json`, `ble-midi.json` — engine runtime state. |
| `/var/cache/pianobox/` | Cached sfizz SDK, engine builds, and the pinned Node toolchain. |
| `/etc/pianobox/install.conf` | Installer-owned `PIANOBOX_PORT`, `PIANOBOX_BLUETOOTH`, `PIANOBOX_MDNS`. |
| `/etc/pianobox/pin` | Installer-managed Hub PIN (4–8 digits, 0600, owner `pianobox-hub`). |

Environment overrides: `PIANOBOX_STATE`, `PIANOBOX_RUNTIME`, `PIANOBOX_RELEASE`,
`PIANOBOX_CACHE` relocate the state, runtime, release, and cache trees, and
`PIANOBOX_TEST_DUMMY=1` makes the engine supervisor expose a JACK dummy output
for tests.

### Limits

Preserve these when touching import, track, or recording code:

- Uploads arrive in 4 MiB chunks; sample imports are limited to 150,000
  entries and 16 MiB per SFZ definition.
- Tracks: 250 MiB and 30 minutes each. Recordings: 3 hours / 1,000,000 events.
  Offline WAV/MP3 renders: takes up to 2 hours.
- The metronome tempo range (30–500 BPM) is duplicated in
  `hub/runtime/metronome.py` and `engine/metronome.h`; keep both in sync.
- Audio is 48 kHz and the limiter is fixed — there is intentionally no user
  control for it.

### Troubleshooting

```sh
systemctl status pianobox-{engine,hub,worker}.service
journalctl -u pianobox-engine.service -b
```

If audio is offline, open **Settings → Devices** and check the output. If the
keyboard is missing, reconnect it and select it there. For Bluetooth, check
`systemctl status bluetooth bluealsa pianobox-bluetooth-agent` and, for a
pairing that fails, `journalctl -u pianobox-bluetooth-agent.service` on the
box. If you forget
the Hub PIN, run `sudo ./install.sh --pin` on the box and set a new one.

If the speakers pop when audio wakes or during reboot, lower the speaker or
amplifier volume before testing. Compare **Settings → System → Restart services**
with **Restart computer**. PianoBox mutes the output's playback mixer control
around stream opening and closing where the device exposes one, so a remaining
pop usually comes from the device or amplifier powering up. If it persists,
note the output device model and which restart triggers it. Once the engine's
outputs are connected, the supervisor opens the mute again even if it was left
muted in the saved ALSA state (for example after powering off during audio
sleep), replaying the first-load cue if that load already finished while the
output was muted, and it leaves the output open on shutdown so that state is
not saved muted.

If `http://<name>.local` does not open, check `hostname -s` and
`systemctl status avahi-daemon` on the box. The installer prints the name Avahi
is actually publishing, which can differ from the hostname until Avahi restarts.
Use the printed LAN address if multicast DNS is blocked on your network.
