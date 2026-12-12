# PianoBox

**Give an old computer a second life, and your piano a better sound.**

PianoBox turns a spare computer into a headless sound engine for a digital
piano or MIDI keyboard. Plug the keyboard in by USB MIDI and connect
speakers or headphones to the computer. You play sampled instruments
such as a grand piano, an electric piano, or strings, controlled from a
phone or tablet, so no screen is needed at the piano.

PianoBox runs on Linux. If your computer does not already have a supported
Linux installed, the setup below starts there: install Debian or Ubuntu
first, then install PianoBox.

[What you need](#what-you-need) · [Setup](#setup) ·
[Find a piano sound](#find-a-piano-sound) · [See the Hub](#see-the-hub) ·
[Development](#development) · [Troubleshooting](#troubleshooting)

<p align="center">
  <img src="images/home.png" width="640" alt="The PianoBox Hub on a tablet in landscape, showing the active instrument, an on-screen keyboard, and a detected chord">
</p>

## In short

Your piano's keys and touch stay the same. PianoBox plays samples you
import instead of the piano's built-in sounds, through speakers or
headphones you choose. If your piano has an AUX IN socket, you can send
the computer's audio there and use the piano's own speakers. It is one
way to get a better sound from an entry-level piano without replacing it.

PianoBox was developed on a Dell Wyse 5070 mini PC (Pentium Silver J5005,
4 GB RAM, 240 GB SSD) and also tested on an Acer Aspire E5-575G laptop.
Once set up, the computer sits by the piano and runs without a monitor.
The same box also handles layered and split presets, backing tracks, the
two-minute Auto-record buffer, a metronome, and practice tracking. All of
that keeps working with the browser closed.

## What you need

- A spare computer: an old laptop, mini PC, or desktop with a USB port and
  a stereo audio output. You need a display and keyboard only for the
  initial setup. Afterwards it can run without a monitor.
- A keyboard or digital piano with USB MIDI output.
- Stereo output from the computer's built-in audio or a USB audio
  interface, to powered speakers, studio monitors, or headphones. A
  Raspberry Pi 5 needs a USB audio interface. Some digital pianos have
  an AUX IN instead. Run the computer's audio output to **AUX IN** with a
  stereo aux cable and play through the piano's own speakers. It is
  simpler, but the sound is limited to what those speakers can do.
- A phone, tablet, or laptop on the same local network, to open the
  **Hub**, the web interface that controls the box.
- Internet access for installation and updates. Once sounds are imported,
  playing works offline.
- Disk space for your sample archives. A large piano library can be
  several gigabytes. How much room you need depends mainly on the size
  of your libraries, not on PianoBox itself.

Use a spare computer for this, and back up anything you need on it before
installing Linux: depending on the choices you make, the Linux installer
can erase the disk.

64-bit Debian 13 (amd64) with systemd is tested. The installer also
targets Debian 12, 64-bit Raspberry Pi OS, and Ubuntu 24.04 and 26.04 LTS
on amd64 or arm64; those setups are still unverified. Windows and macOS
cannot host PianoBox itself, though they can be used to make the Linux
install USB, browse the Hub, or deploy PianoBox over SSH. See the
[platform requirements](FEATURES.md#system-requirements-and-supported-platforms-technical).

## How it fits together

![Wiring diagram showing a digital piano, keyboard, or MIDI controller connected to PianoBox by USB MIDI, external speakers or studio monitors connected to its stereo audio output, and a phone opening the Hub over Wi-Fi.](images/hardware-setup.svg)

Connect your digital piano, keyboard, or MIDI controller to the computer
over USB MIDI. Run stereo audio from the computer's built-in output or a
USB audio interface to powered external speakers or studio monitors. To
open the Hub, join the same local network on your phone over Wi-Fi and
enter the box's address in your browser.

## Setup

`Old computer → Install Linux → Install PianoBox → Connect and play`

### 1. Install Linux

Skip this step if the computer already runs a supported Linux (see
[What you need](#what-you-need)).

1. Download the official installer: [64-bit Debian 13](https://www.debian.org/download/)
   (recommended, and tested) or an
   [Ubuntu LTS](https://ubuntu.com/download/desktop) release (24.04 or
   26.04, targeted and not yet verified).
2. Copy the installer to a USB stick using a USB imaging tool.
3. Plug the USB stick into the old computer, power it on, and boot from
   the USB stick. Follow the installer's standard options. Connect the computer 
   to your network while installing (wired is simplest). Create your user account.
4. When the install finishes, remove the USB stick, reboot, and log in
   once. You can optionally update the system packages:

   ```sh
   sudo apt update && sudo apt upgrade
   ```

### 2. Install PianoBox

Clone the repository onto the Linux computer:

```sh
git clone https://github.com/amuhaimin02/pianobox.git
cd pianobox
```

If `git` is not installed, add it first (`sudo apt update && sudo apt install
git` on Debian, Ubuntu, or Raspberry Pi OS). The installer needs internet
access to download its build dependencies.

Then start the installer from the repository folder:

```sh
sudo ./install.sh
```

To install on the box from another computer with SSH access to it, clone the
repository on that computer and run:

```sh
./deploy.sh user@host
```

On the first interactive install, you choose the Hub port (80 by default),
whether to enable Bluetooth and mDNS (both on by default), and whether to
set a Hub PIN (off by default). The first build takes a while. When it
finishes, the installer prints the box's LAN address and, if mDNS is
enabled, its `.local` address.

Keep the Hub on a trusted network. It uses plain HTTP even with a PIN, so
keep its port off the public internet.

### 3. First sounds, first play

1. Open the printed address in a browser on the same network.
2. In the **Setup guide**, choose your audio output and MIDI input.
3. Import a sample archive, add your first instrument, and try the
   keyboard test. Use **Live play** to switch sounds after setup.

## Find a piano sound

PianoBox starts with an empty instrument list. To add a sound after setup,
go to **Live play → Samples → Add sample archive**. Upload a ZIP, RAR, 7z,
or TAR archive (such as `.tar.gz` or `.tar.xz`) containing the SFZ files
and their audio samples, or paste a direct download link. Once it's
imported, choose an SFZ file from the archive and select
**Save instrument**. To balance a sound automatically, select **Suggest**
beside the pre-gain slider; PianoBox measures the sound and applies the
correction, leaving headroom under the limiter so the loudest notes stay
clean. Bright sounds get a small extra trim so they don't overpower warmer
ones.

| Library | Sound | Size | Licence |
| --- | --- | --- | --- |
| [Accurate-Salamander Grand Piano](https://www.ir.isas.jaxa.jp/~cyamauch/AccurateSalamander/) | A remastered Yamaha C5 grand with 16 velocity layers. | About 800 MB (FLAC ZIP) or 1.6 GB (WAV ZIP) | CC BY 3.0 |
| [jRhodes3c](https://sfzinstruments.github.io/pianos/jrhodes3c/) | A 1977 Rhodes Mark I Stage 73 with a bell-like tone that bites when you play harder. | 18 MB | CC BY-NC-SA 4.0 |
| [Greg Sullivan E-Pianos](https://sfzinstruments.github.io/pianos/greg_sullivan_e-pianos) | Yamaha CP80 electric grand, Hohner Pianet T, and Wurlitzer EP200 in one download.| 21.5 MB | CC BY 3.0 |
| [VSCO 2 Community Edition](https://versilian-studios.com/vsco-community/) | Strings, winds, brass, and percussion. Choose the Vanilla SFZ version. | About 3 GB installed | CC0 |

For Accurate-Salamander, look for the file marked **Recommended** in
`sfz_live` for half-pedalling. Try `sfz_minimum` if you're running on a
lower-powered box. Browse more sounds at [SFZ Instruments](https://sfzinstruments.github.io/pianos/)
and [Karoryfer Samples](https://shop.karoryfer.com/pages/free-samples).

## See the Hub

| Live play | Tracks |
| :---: | :---: |
| <img src="images/live.png" width="265" alt="Live play showing the instruments, presets, and samples tabs"> | <img src="images/tracks.png" width="265" alt="Tracks showing a waveform, playback controls, and a list of tracks"> |
| Layer or split up to three instruments in a preset. Set their gain and octave shifts to suit the part. | Slow down a backing track without changing its pitch, shuffle the track list, or loop the bars you're working on with `Repeat A–B`. |

| Recordings | Practice |
| :---: | :---: |
| <img src="images/recordings.png" width="265" alt="Recordings showing playback controls, Auto-record, and saved takes"> | <img src="images/practice.png" width="265" alt="Practice showing today's playing time, a calendar, and time by hour"> |
| Trim a MIDI take and export it as MIDI, WAV, or MP3. If you forgot to hit record, Auto-record holds the last two minutes of playing. | See how much you played today and browse past sessions. PianoBox keeps track as you play. |

| Metronome | Bluetooth |
| :---: | :---: |
| <img src="images/metronome.png" width="265" alt="Metronome showing tempo, beat indicators, and the click sound controls"> | <img src="images/bluetooth.png" width="265" alt="Bluetooth showing the pairing controls and paired devices"> |
| Tap in a tempo from 30 to 500 BPM and choose from 60 click sounds. | Stream a track from your phone to the box's speakers, or connect a Bluetooth LE MIDI app. |

Samples, backing tracks, recordings, and settings live on the box. Use the
Hub's **Volume** panel to balance the instrument, backing track, and click.
Backing tracks, the metronome, and practice tracking keep running with the
Hub closed. For MIDI shortcuts, velocity calibration, and the rest of the
controls, see the [feature reference](FEATURES.md).

On a keyboard with uniform touch, try **Settings → Calibration →
Bass–treble response**. With Calibration on, moving the slider above
**Off** gradually reduces velocity sensitivity in the bass and increases
it in the treble. The keyboard preview below the velocity curves shows
the change for soft, medium, and hard touches. Middle C keeps its
calibrated response. The physical keys feel the same under your fingers.

## Update or remove PianoBox

To update, pull the latest version in the repository folder, then rerun
the installer (or `./deploy.sh user@host` from your computer). The
installer reuses your choices and caches build dependencies. Run
`sudo ./install.sh --help` for options such as `--port 8080`,
`--no-bluetooth`, and `--pin`.

To remove PianoBox and keep your data:

```sh
sudo ./uninstall.sh
```

To also delete samples, tracks, recordings, and settings, run
`sudo ./uninstall.sh --clear-data` instead.

## Development

You can work on the Hub UI on any machine with Node 24 or newer and npm,
including macOS and Windows. PianoBox itself runs on Linux, so the native
engine, release build, installer, and hardware probes need Linux and
systemd.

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

Activate a virtualenv first if you use one.

## Troubleshooting

- No sound after a long pause: audio may be sleeping. Press a key on a
  USB keyboard, or use **Wake** in the Hub. The timeout is under
  **Settings → General → Power management**.
- No sound or missing keyboard: open **Settings → Devices**, check the
  selected output and MIDI input, and reconnect the keyboard if needed.
- Audio dropouts: check the dropout count in **Settings → Devices** and
  try a larger **Audio buffer** if the count keeps rising.
- The `.local` address won't open: use the LAN address printed by the
  installer. Some networks block mDNS, which `.local` names rely on.
- Bluetooth won't pair: in the Hub open **Bluetooth** and select **Pair**,
  then choose **PianoBox Audio** on the device to stream music, or
  **PianoBox MIDI** inside a MIDI app. The same box can appear under both
  names because they are its two Bluetooth services. Some older devices ask
  for a PIN during pairing; enter `0000`.
- Forgot the Hub PIN: run `sudo ./install.sh --pin` on the box to set a
  new one.

For service logs, speaker pops, and data paths, see the
[technical reference](FEATURES.md#running-data-and-troubleshooting-technical).

## License

PianoBox is licensed under [GPL-3.0-or-later](LICENSE). See
[third-party notices](THIRD_PARTY_NOTICES.md) for component licences.
