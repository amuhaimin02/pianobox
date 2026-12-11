## [Unreleased]

### Added

- More assignable shortcuts: previous metronome click sound, octave shift steps, resets for metronome tempo, beats, click sound, and octave shift, go to start/end of a recording, and Bluetooth rewind and fast forward.

### Changed

- The shortcut list no longer shows a category for each action; each item shows only its name. Several shortcut names were renamed to stay unambiguous without the category, and volume and click-sound shortcut identifiers now follow the plus/minus naming used by the other stepped actions.
- Existing shortcut assignments for the renamed volume and click-sound actions are not carried over.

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
