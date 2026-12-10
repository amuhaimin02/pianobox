#!/usr/bin/env bash
# Shared by the installer and the distribution build checks.
#
# Beyond these packages, PianoBox assumes a standard Debian/Ubuntu base
# system. install.sh and the build scripts use these tools directly and do
# not install them: bash, coreutils, findutils, util-linux (flock, runuser),
# systemd (systemctl, busctl), dpkg/apt, shadow (useradd, groupadd, usermod,
# gpasswd), hostname, sed, awk, grep, and tar. They ship with the supported
# Debian 12/13, Raspberry Pi OS, and Ubuntu 24.04/26.04 images. systemd is
# also a runtime requirement — the services are systemd units and the Hub's
# restart/reboot/power-off actions go through systemctl/polkit — so a
# non-systemd or minimal image without these tools is unsupported.
# (software-properties-common / add-apt-repository is the one exception: it
# is installed on demand by install.sh on Ubuntu when x42-plugins is missing
# from the enabled repositories.)
#
# libasound2-plugins is Bluetooth-only: it provides the ALSA `type jack` PCM
# (`pianobox_bt` in deploy/pianobox-bt.conf) that bluealsa-aplay writes to.
# The main engine path (jackd -d alsa, aplay -l, --output-capabilities) uses
# the libasound2 core library only.
pianobox_packages=(
  alsa-utils build-essential ca-certificates cmake curl ffmpeg gunicorn jackd2
  lame libasound2-dev libglib2.0-dev libjack-jackd2-dev libjson-c-dev
  liblilv-dev libsndfile1-dev librubberband-dev pkg-config polkitd python3
  python3-flask python3-libarchive-c x42-plugins xz-utils
)
pianobox_bluetooth_packages=(
  bluez bluez-alsa-utils bluez-tools libasound2-plugins python3-dbus
)
pianobox_mdns_packages=(
  avahi-daemon
)
