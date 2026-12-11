# PianoBox

Turn a spare Linux computer into a piano that plays SFZ instruments. Plug in
a USB MIDI keyboard and connect speakers or headphones, then pick a sound in
the **Hub** from your phone, tablet, or laptop. Once it’s set up, you can close
the browser and keep playing.

[Hardware setup](#suggested-hardware-setup) · [Install](#install) · [Find a piano sound](#find-a-piano-sound) ·
[See the Hub](#see-the-hub) · [Development](#development) · [Troubleshooting](#troubleshooting)

<p align="center">
  <img src="images/home.png" width="640" alt="The PianoBox Hub on a tablet in landscape, showing the active instrument, an on-screen keyboard, and a detected chord">
</p>

## What you’ll need

- A Linux computer you can leave by the keyboard. A mini PC or an old laptop
  works well. After installation, the box can run without a monitor or desktop.
- A USB MIDI keyboard and a stereo output. Use built-in audio or a USB audio
  interface with headphones or powered speakers. For a Raspberry Pi 5, plan
  on a USB audio interface. A compatible Bluetooth adapter can also receive
  MIDI from apps or stream audio to the box.
- A wired or Wi-Fi network shared by the box and the device you’ll use to open
  the Hub. You’ll need internet access for installation and updates. Playing
  with sounds you’ve already imported works offline.

PianoBox runs day to day on a **Dell Wyse 5070** with an Intel Pentium Silver
J5005, 4 GB RAM, and a 240 GB SSD. It’s also been tested headless on an
**Acer Aspire E5-575G** with a seventh-generation Core i5. Allow disk space
for the sample archives you plan to use.

**Tested OS** · Debian 13 (amd64) with systemd. The installer also targets
Debian 12, 64-bit Raspberry Pi OS, and Ubuntu 24.04 and 26.04 LTS on amd64 or
arm64. Those setups are still unverified. See the
[platform requirements](FEATURES.md#system-requirements-and-supported-platforms-technical).

## Suggested hardware setup

![Wiring diagram showing a digital piano, keyboard, or MIDI controller connected to PianoBox by USB MIDI, external speakers or studio monitors connected to its stereo audio output, and a phone opening the Hub over Wi-Fi.](images/hardware-setup.svg)

Connect your digital piano, keyboard, or MIDI controller to the computer over
USB MIDI. Run stereo audio from the computer’s built-in output or a USB audio
interface to powered external speakers or studio monitors. To open the **Hub**,
join the same local network on your phone over Wi-Fi and enter the box’s
address in your browser.

## Install

Clone the repository onto the Linux box:

```sh
git clone https://github.com/amuhaimin02/pianobox.git
cd pianobox
```

If `git` is not installed, add it first (`sudo apt update && sudo apt install
git` on Debian, Ubuntu, or Raspberry Pi OS). The installer needs internet access
to download its build dependencies.

Then start the installer from the repository folder:

```sh
sudo ./install.sh
```

To install on the box from another computer with SSH access to it, clone the
repository on that computer and run:

```sh
./deploy.sh user@host
```

On the first interactive install, choose the Hub port (80 by default),
whether to enable Bluetooth and mDNS (both on by default), and whether to set
a Hub PIN (off by default). The first build takes a while. When it finishes,
the installer prints the box’s LAN address and, if mDNS is enabled, its
`.local` address.

1. Open the printed address in a browser on the same network.
2. In the **Setup guide**, choose your audio output and MIDI input.
3. Import a sample archive, add your first instrument, and try the keyboard
   test. Use **Live play** to switch sounds after setup.

Keep the Hub on a trusted network. It uses plain HTTP even with a PIN, so keep
its port off the public internet.

## Find a piano sound

PianoBox starts with an empty instrument list. To add a sound after setup, go
to **Live play → Samples → Add sample archive**. Upload a ZIP, RAR, 7z, or TAR
archive (such as `.tar.gz` or `.tar.xz`) containing the SFZ files and their
audio samples, or paste a direct download link. Once it’s imported, choose an SFZ file from the archive and select
**Save instrument**. To balance a sound automatically, select **Suggest** beside
the pre-gain slider; PianoBox measures the sound and applies the correction.

| Library | Sound | Size | Licence |
| --- | --- | --- | --- |
| [Accurate-Salamander Grand Piano](https://www.ir.isas.jaxa.jp/~cyamauch/AccurateSalamander/) | A remastered Yamaha C5 grand with 16 velocity layers. | About 800 MB (FLAC ZIP) or 1.6 GB (WAV ZIP) | CC BY 3.0 |
| [jRhodes3c](https://sfzinstruments.github.io/pianos/jrhodes3c/) | A 1977 Rhodes Mark I Stage 73 with a bell-like tone that bites when you play harder. | 18 MB | CC BY-NC-SA 4.0 |
| [Greg Sullivan E-Pianos](https://sfzinstruments.github.io/pianos/greg_sullivan_e-pianos) | Yamaha CP80 electric grand, Hohner Pianet T, and Wurlitzer EP200 in one download.| 21.5 MB | CC BY 3.0 |
| [VSCO 2 Community Edition](https://versilian-studios.com/vsco-community/) | Strings, winds, brass, and percussion. Choose the Vanilla SFZ version. | About 3 GB installed | CC0 |

For Accurate-Salamander, look for the file marked **Recommended** in
`sfz_live` for half-pedalling. Try `sfz_minimum` if you’re running on a
lower-powered box. Browse more sounds at [SFZ Instruments](https://sfzinstruments.github.io/pianos/)
and [Karoryfer Samples](https://shop.karoryfer.com/pages/free-samples).

## See the Hub

| Live play | Tracks |
| :---: | :---: |
| <img src="images/live.png" width="265" alt="Live play showing the instruments, presets, and samples tabs"> | <img src="images/tracks.png" width="265" alt="Tracks showing a waveform, playback controls, and a list of tracks"> |
| Layer or split up to three instruments in a preset. Set their gain and octave shifts to suit the part. | Slow down a backing track without changing its pitch, shuffle the track list, or loop the bars you’re working on with **Repeat A–B**. |

| Recordings | Practice |
| :---: | :---: |
| <img src="images/recordings.png" width="265" alt="Recordings showing playback controls, Auto-record, and saved takes"> | <img src="images/practice.png" width="265" alt="Practice showing today's playing time, a calendar, and time by hour"> |
| Trim a MIDI take and export it as MIDI, WAV, or MP3. If you forgot to hit record, **Auto-record** holds the last two minutes of playing. | See how much you played today and browse past sessions. PianoBox keeps track as you play. |

| Metronome | Bluetooth |
| :---: | :---: |
| <img src="images/metronome.png" width="265" alt="Metronome showing tempo, beat indicators, and the click sound controls"> | <img src="images/bluetooth.png" width="265" alt="Bluetooth showing the pairing controls and paired devices"> |
| Tap in a tempo from 30 to 500 BPM and choose from 60 click sounds. | Stream a track from your phone to the box’s speakers, or connect a Bluetooth LE MIDI app. |

Samples, backing tracks, recordings, and settings live on the box. Use the
Hub’s **Volume** panel to balance the instrument, backing track, and click.
Backing tracks, the metronome, and practice tracking keep running with the Hub
closed. For MIDI shortcuts, velocity calibration, and the rest of the
controls, see the [feature reference](FEATURES.md).

On a keyboard with uniform touch, try **Settings → Calibration → Bass–treble
response**. With Calibration on, moving the slider above **Off** gradually
reduces velocity sensitivity in the bass and increases it in the treble.
The keyboard preview below the velocity curves shows the change for soft,
medium, and hard touches. Middle C keeps its calibrated response. The physical
keys feel the same under your fingers.

## Update or remove PianoBox

To update, pull the latest version in the repository folder, then rerun the
installer (or `./deploy.sh user@host` from your computer). The installer reuses
your choices and caches build dependencies. Run `sudo ./install.sh --help` for
options such as `--port 8080`, `--no-bluetooth`, and `--pin`.

To remove PianoBox and keep your data:

```sh
sudo ./uninstall.sh
```

To also delete samples, tracks, recordings, and settings, run
`sudo ./uninstall.sh --clear-data` instead.

## Development

The Hub is a Flask app in `hub/` and a Svelte 5 client in `hub/client/`. You can
work on the UI on any machine with Node 24 or newer and npm:

```sh
./simulate.sh              # http://127.0.0.1:8767 with simulated data
PIANOBOX_PIN=1234 ./simulate.sh   # preview the sign-in screen

cd hub/client
npm test                   # pure helper tests, node --test
npm run typecheck
npm run build
```

Run the Python tests from the project root:

```sh
PYTHONPATH=hub python3 -m unittest discover -s tests
```

Activate a virtualenv first if you use one. The native engine, release build,
installer, and hardware probes need Linux and systemd; a macOS checkout can run
the Python suite and the Hub UI. See the
[feature reference](FEATURES.md) for architecture, on-box paths, and limits.

## Troubleshooting

- **No sound after a long pause.** Audio may be sleeping. Press a key on a USB
  keyboard, or use **Wake** in the Hub. The timeout is under
  **Settings → General → Power management**.
- **No sound or missing keyboard.** Open **Settings → Devices**, check the
  selected output and MIDI input, and reconnect the keyboard if needed.
- **Audio dropouts.** Check the dropout count in **Settings → Devices** and
  try a larger **Audio buffer** if the count keeps rising.
- **The `.local` address won’t open.** Use the LAN address printed by the
  installer. Some networks block mDNS, which `.local` names rely on.
- **Forgot the Hub PIN.** Run `sudo ./install.sh --pin` on the box to set a
  new one.

For service logs, speaker pops, and data paths, see the
[technical reference](FEATURES.md#running-data-and-troubleshooting-technical).

## License

PianoBox is licensed under [GPL-3.0-or-later](LICENSE). See
[third-party notices](THIRD_PARTY_NOTICES.md) for component licences.
