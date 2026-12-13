## [0.6.0]

### Added

- Metronome beats per bar now go up to 16, up from 12.
- Each pedal input can now be set to None, so it has no pedal function. A pedal set to None can still be used as a shortcut input.

### Changed

- Hub pages, panels, dialogs, menus, and toasts now fade and rise briefly instead of changing instantly; cards glide to their new height when content replaces a loading, empty, or failed-load state, list rows glide when reordered, and switching the theme crossfades its colors. With reduced motion turned on, changes are instant.
- The last chord stays on Home while you release its notes one by one. It fades out only when every note is released; pressing notes during the fade cancels it and restores the last chord unless the notes form a new chord.
- PianoBox MIDI is now discoverable whenever Bluetooth is on, not only during pairing, so a device list may show both PianoBox Audio (for music playback) and PianoBox MIDI (for a MIDI app) for the same box.

### Fixed

- Fixed Bluetooth pairing being rejected when starting Pair from the Hub; pairing is now accepted during the two-minute Pair window or to renew a device that is already paired, and a device that asks for a PIN during pairing uses 0000.

## [0.5.0]

### Changed

- Recording playback no longer advances to the next take when a take ends. The recording loop button is now simply Off (no loop) or On (repeat the current take when it ends); Previous and Next still move between takes manually.
- Sound previews are transposed by octaves when the preview phrase falls outside a sound's range, so a sound that only covers the low or high end of the keyboard (for example, a bass sound) is played in an octave it actually covers instead of missing notes.
- Suggest beside an instrument's pre-gain now leaves headroom under the limiter: the loudest measured notes, including full-velocity playing, stay 1 dB below its ceiling, so normal playing rarely pushes into limiting.
- Suggest now trims bright sounds a little extra, up to 8 dB, so they don't overpower warmer ones at the same measured loudness. The result depends only on the sound measured, so running Suggest again on the same sound gives the same value.
- Imports, downloads, renders, and loudness checks now run alongside each other instead of queueing behind one long-running one, so a long download doesn't block a loudness check, and vice versa.

### Fixed

- Fixed imports, downloads, renders, and loudness checks that stop responding being left stuck showing progress; they are now stopped and show “The operation stopped responding and was stopped. Try again.”
- Fixed the start-up confirmation sound being missed when the active sound finished loading while the output was still muted as audio came online; it now plays once the output is ready.
- Files included by another sample definition are no longer listed as invalid definitions in the Samples tab when they fail on their own; the including definition carries its sounds.
- Fixed the Bluetooth page showing “Unknown title” or “Not Provided” when a connected device has nothing playing; it now shows “Nothing playing” instead.

## [0.4.0]

### Changed

- The confirmation sounds (cues) have been replaced with new short sounds.

### Fixed

- Fixed the output being left muted when audio comes back online, for example after powering off while audio was sleeping, so sound returns on its own.
- Fixed the unplayed side of the track waveform showing white instead of the accent color at 1× and 2× zoom.

## [0.3.0]

### Added

- Sound preview in the sample, instrument, and saved-sound pickers: a play button on each row plays a short phrase through that sound without changing the current selection, and pressing it again stops the preview. In the preset editor, it previews the instrument picked for that slot on its own.
- Keep screen on, in Settings → General → Power management, keeps the screen awake while the Hub tab is visible. It applies only to the current browser on this device.
- Recording loop is now Off, One (repeat the current take), or All (repeat the whole list). The recording transport also has Previous and Next buttons to move between takes; Previous restarts the current take when more than three seconds have played.
- More assignable shortcuts: previous metronome click sound, octave shift steps, resets for metronome tempo, beats, click sound, and octave shift, go to start/end of a recording, and Bluetooth rewind and fast forward.

### Changed

- Sleep audio moved from Settings → Devices to Settings → General → Power management.
- Recording names and dates now include the year, use dashes, and show 12-hour times, for example `Auto-record - Dec 8, 2026 - 3:45 PM`.
- Link downloads for tracks and sample archives now explain that the link must point directly to a file, not a web page.
- The shortcut list no longer shows a category for each action; each item shows only its name. Several shortcut names were renamed to stay unambiguous without the category, and the volume and click-sound actions now use the same plus/minus names as the other stepped actions.
- Existing shortcut assignments for the renamed volume and click-sound actions are not carried over.

### Fixed

- Fixed the `.local` Hub address sticking to a stale address, so the Hub stays reachable at its `.local` name after network changes.

## [0.2.0]

### Added

- Idle audio sleep can turn audio off after a chosen period of inactivity; playing wakes it again.
- Track loop is now Off, One (repeat the current track), or All (repeat the whole list).
- Track shuffle plays the track list in shuffled order, each track once per pass.
- Previous and Next buttons in the track transport. Previous restarts the current track when more than three seconds have played.
- Bluetooth playback controls: when the connected device reports its playback, the Bluetooth page shows the current track and position and offers Previous, Rewind, Play/Pause, Fast forward, and Next for that device.
- Assignable shortcuts for track shuffle and for Bluetooth play/pause, next, and previous.

### Changed

- The Bluetooth page's main button is now labelled Pair, Stop pairing, or Disconnect, and disconnecting asks for confirmation first.
- The Home Bluetooth tile shows playback time while a connected device is playing.
- Refined labels throughout the Hub and the chord display.
- Text fields no longer take focus automatically when a dialog opens.
- Reduced CPU use while PianoBox is idle.

### Fixed

- Instrument pre-gain is now saved when creating an instrument.
- Fixed wake-up from audio sleep and pops when changing output.
- Fixed the height of the banner shown while audio is sleeping.
- Fixed the layout of upload and download progress areas and pop-up menus.

## [0.1.0]

### Added

- First release: PianoBox turns a Linux computer into a headless instrument played from a USB or Bluetooth MIDI keyboard, controlled from the Hub in a browser.
- Instruments and presets built from imported sample archives, with mixing, metronome, backing-track playback, recording and Auto-record, Bluetooth audio, and practice tracking.
