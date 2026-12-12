# Third-party notices

PianoBox itself is licensed under GPL-3.0-or-later. See [LICENSE](LICENSE).
This file summarises the third-party components PianoBox ships, builds, loads
at runtime, or uses through system services. It is a summary, not a substitute
for the full licence texts: on an installed box the release carries the full
texts in `/opt/pianobox/current/licenses/` (`LICENSE`,
`THIRD_PARTY_NOTICES.md`, `sfizz/…`, and `hub-client.md`), and every Debian
package keeps its own copyright file at `/usr/share/doc/<package>/copyright`.

## Built into the PianoBox release

- [sfizz](https://github.com/sfztools/sfizz) (BSD-2-Clause) — the SFZ sampler.
  The installer builds the pinned
  [sfizz 1.2.3 release source](https://github.com/sfztools/sfizz-ui/releases/tag/1.2.3)
  (SHA-256 checked in `deploy/build.sh`) and installs `libsfizz` plus
  `sfizz_render` into the release. Every `LICENSE*`/`COPYING*` file from that
  source tree is copied to `licenses/sfizz/` in the release, including
  licences for sfizz's bundled external components and for optional plugins
  (LV2/VST3/AU) that this build does not compile.
- The Hub browser bundle, built from `hub/client/`:
  [Svelte](https://github.com/sveltejs/svelte) (MIT),
  [Lucide](https://lucide.dev) icons via `@lucide/svelte` (ISC),
  [clsx](https://github.com/lukeed/clsx) (MIT, transitive dependency), and
  the [Geist](https://github.com/vercel/geist-font) typeface via
  `@fontsource-variable/geist` (SIL Open Font License 1.1). The client build
  generates the full bundled-licence list (`build.license` in the Vite
  config) and the installer installs it as `licenses/hub-client.md`.
- The tiny silent MP4/WebM videos in `hub/client/src/assets/keep-screen.*`,
  played to keep a phone screen awake when the Wake Lock API is unavailable,
  are taken from [NoSleep.js](https://github.com/richtr/NoSleep.js) (MIT):

  Copyright (c) Rich Tibbett. Permission is hereby granted, free of charge, to
  any person obtaining a copy of this software and associated documentation
  files (the "Software"), to deal in the Software without restriction,
  including without limitation the rights to use, copy, modify, merge,
  publish, distribute, sublicense, and/or sell copies of the Software, and to
  permit persons to whom the Software is furnished to do so, subject to the
  following conditions: The above copyright notice and this permission notice
  shall be included in all copies or substantial portions of the Software. THE
  SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
  IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
  FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
  AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
  LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
  FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
  IN THE SOFTWARE.

## PianoBox's own audio assets

The cue WAVs, cue mixer, and gain scan come from PianoBox's previous version
and are PianoBox's own work under GPL-3.0-or-later above.

The metronome click samples come from the Metronomes pack recorded by Ludwig
Peter Müller in December 2020. The pack is distributed as
`assets/Metronomes.zip` and the installer extracts it into the release's
`assets/metronomes/`.

The pack is free to use under
[Creative Commons CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/).
To the extent possible under law, Ludwig Peter Müller has waived all copyright
and related or neighboring rights to the samples.
Contact: muellerwig@gmail.com

## Loaded at runtime from the distribution

These are installed by `deploy/dependencies.sh` as Debian packages and loaded
or linked by the native engine and Hub; each package's
`/usr/share/doc/<package>/copyright` is authoritative. Licence identifiers
below are as packaged by Debian 13.

- [x42 Digital Peak Limiter](https://www.x42-plugins.com/x42/x42-limiter) —
  the fixed stereo limiter in the audio path. PianoBox hosts it as an LV2
  plugin (`http://gareus.org/oss/lv2/dpl#stereo`) through Lilv, from the
  distro's `x42-plugins` package.
- [Rubber Band](https://breakfastquay.com/rubberband/) (GPL-2.0-or-later) —
  pitch-preserving speed changes for backing tracks, from the distro's
  `librubberband` package.
- JACK2 (`jackd2`, LGPL-2.1-or-later as packaged) — the private audio/MIDI
  server the engine runs through, including its ALSA backend.
- ALSA (`alsa-utils`, and the `libasound2` core library, LGPL-2.1-or-later as
  packaged) — device enumeration and capabilities. The Bluetooth integration
  additionally uses the ALSA `type jack` plugin from `libasound2-plugins`
  (`pcm.pianobox_bt`), which `bluealsa-aplay` writes to.
- Lilv and the LV2 headers (ISC as packaged in `liblilv-dev`) — LV2 plugin
  hosting for the limiter above.
- libsndfile (`libsndfile1`, LGPL-2.1-or-later as packaged) — audio file
  reading/writing for tracks, recordings, and renders.
- json-c (`libjson-c5`, Expat as packaged) and GLib/GIO (`libglib2.0-0t64`,
  LGPL-2.1-or-later as packaged) — the engine snapshot/control socket and the
  Bluetooth MIDI bridge (`gio-unix-2.0`).
- libarchive, via `python3-libarchive-c` (CC0 wrapper, as packaged) —
  ZIP/RAR/7z sample-archive extraction.
- LAME (`lame`, LGPL-2.0-or-later as packaged) — MP3 encoding for recording
  downloads.

## Hub server and system services (distribution packages)

- Flask and Werkzeug (`python3-flask`, `python3-werkzeug`, BSD-3-Clause as
  packaged) and Gunicorn (`gunicorn`, MIT) — the Hub's HTTP API and server.
- SQLite (`libsqlite3-0`, public-domain dedication), used through Python's
  standard-library `sqlite3` — the shared Hub/worker database.
- D-Bus and dbus-python (`python3-dbus`), with PyGObject (`python3-gi`) for
  the pairing agent's GLib main loop — Bluetooth control over the system
  bus; polkitd mediates the Hub's privileged restart/reboot/power-off actions.
- BlueZ (`bluez`, GPL-2.0-or-later as packaged) and BlueALSA
  (`bluez-alsa-utils`) — Bluetooth audio and MIDI, when the installer option
  is enabled.
- Avahi (`avahi-daemon`) — publishing the Hub as `http://<hostname>.local`,
  when the installer option is enabled.

## Build-time only (not shipped in the release)

These are downloaded or installed only to build PianoBox on the target box;
they are not part of the installed release:

- Node.js 24.23.0 — pinned with per-architecture SHA-256 checksums in
  `deploy/build-client.sh`, used only to build the Hub client bundle above.
- CMake, `build-essential`, and `pkg-config` — to compile sfizz and the
  PianoBox engine.

Distribution packages in this section (JACK, ALSA utilities, BlueZ, BlueALSA,
Avahi, D-Bus, polkit, and the rest of `deploy/dependencies.sh`) likewise remain
the distribution's packages on the installed system; their copyright files
under `/usr/share/doc/` apply.
