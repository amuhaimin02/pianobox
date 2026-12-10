#!/usr/bin/env bash
set -euo pipefail
umask 022

fail() { printf 'PianoBox: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage: sudo ./uninstall.sh [--keep-data|--clear-data]

Remove PianoBox services, units, configuration, releases, build cache, and
runtime directories from this machine.

By default /var/lib/pianobox is kept so a later install can reuse the
database, sample archives, tracks, recordings, and settings. The
pianobox-engine and pianobox-hub users and the pianobox group are kept too,
so the data keeps valid ownership.

  --keep-data    Keep /var/lib/pianobox (the default).
  --clear-data   Also delete /var/lib/pianobox and remove the PianoBox users
                 and group. Deletes the database, sample archives, tracks,
                 recordings, and settings. This cannot be undone.

OS packages and Bluetooth pairings are left alone in both modes.
EOF
}

keep_data=yes
while (( $# )); do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --keep-data) keep_data=yes; shift ;;
    --clear-data) keep_data=no; shift ;;
    *) fail 'Use --help for options.' ;;
  esac
done

(( EUID == 0 )) || fail 'Run sudo ./uninstall.sh.'
[[ -d /run/systemd/system ]] || fail 'PianoBox needs a running systemd.'

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
prefix=/opt/pianobox
state=/var/lib/pianobox
cache=/var/cache/pianobox
avahi=/etc/avahi/services/pianobox.service
old_avahi=/etc/avahi/services/pianobox-v1.service
polkit_rule=/etc/polkit-1/rules.d/50-pianobox.rules
bluealsa_dropin=/etc/systemd/system/bluealsa.service.d/pianobox.conf
alsa_config=/etc/alsa/conf.d/90-pianobox-bt.conf
bluetooth_dropin=/etc/systemd/system/bluetooth.service.d/pianobox.conf
bluetooth_main=/etc/bluetooth/main.conf
bluetooth_config=$project/deploy/bluetooth_config.py
units=(pianobox-engine.service pianobox-worker.service pianobox-hub.service)
bluetooth_units=(pianobox-bluetooth-agent.service pianobox-bluetooth-setup.service)
all_units=("${units[@]}" "${bluetooth_units[@]}")

exec 9>/run/lock/pianobox-install
flock -n 9 || fail 'Another PianoBox install or uninstall is running.'

manage_services() {
  command systemctl "$@" 9>&-
}

if [[ $keep_data == yes ]]; then
  printf 'Removing PianoBox; user data in %s will be kept.\n' "$state"
else
  printf 'Removing PianoBox; user data in %s will be deleted.\n' "$state"
fi

# Stop everything before deleting the release the units point at.
manage_services disable --now "${all_units[@]}" >/dev/null 2>&1 || true
manage_services disable --now bluealsa.service >/dev/null 2>&1 || true
manage_services stop bluealsa-aplay.service >/dev/null 2>&1 || true
sleep 1
pkill -f '/opt/pianobox/current/bin/pianobox-engine' 2>/dev/null || true
pkill -f 'runtime.engine_service' 2>/dev/null || true
pkill -f 'runtime.worker' 2>/dev/null || true
pkill -f 'gunicorn.*wsgi:create_app' 2>/dev/null || true
pkill -f 'jackd --name pianobox' 2>/dev/null || true
sleep 1

for unit in "${all_units[@]}"; do
  rm -f -- "/etc/systemd/system/$unit"
done
rm -f -- /etc/systemd/system/multi-user.target.wants/pianobox-*.service
rm -rf -- /etc/systemd/system/pianobox-*.service.d
manage_services daemon-reload
manage_services reset-failed "${all_units[@]}" >/dev/null 2>&1 || true

rm -rf -- /etc/pianobox
rm -f -- "$avahi" "$old_avahi" "$polkit_rule" "$alsa_config"
rm -f -- "$bluealsa_dropin" "$bluetooth_dropin"
rmdir -- /etc/systemd/system/bluealsa.service.d 2>/dev/null || true
rmdir -- /etc/systemd/system/bluetooth.service.d 2>/dev/null || true

# Undo the BlueZ speaker identity. Keep pairings in /var/lib/bluetooth.
if [[ -f $bluetooth_config && -f $bluetooth_main ]]; then
  python3 "$bluetooth_config" --remove "$bluetooth_main" || \
    printf 'The BlueZ identity could not be removed from %s.\n' "$bluetooth_main" >&2
elif [[ -f $bluetooth_main ]]; then
  printf 'Cannot reset the BlueZ identity: %s is missing.\n' "$bluetooth_config" >&2
fi
manage_services restart bluetooth.service >/dev/null 2>&1 || true
if command -v bluetoothctl >/dev/null 2>&1; then
  for _ in {1..20}; do
    timeout 5 bluetoothctl show >/dev/null 2>&1 && break
    sleep 0.5
  done
  timeout 5 bluetoothctl power on >/dev/null 2>&1 || true
  timeout 5 bluetoothctl system-alias "$(hostname -s)" >/dev/null 2>&1 || true
fi
manage_services reload-or-restart avahi-daemon.service >/dev/null 2>&1 || true

rm -rf -- "$prefix" "$cache" /run/pianobox-engine

if [[ $keep_data == no || ! -d $state ]]; then
  rm -rf -- "$state"
  for user in pianobox-engine pianobox-hub pianobox-audio; do
    if id "$user" >/dev/null 2>&1; then
      pkill -u "$user" 2>/dev/null || true
      sleep 0.2
      userdel "$user" >/dev/null 2>&1 || true
    fi
  done
  groupdel pianobox >/dev/null 2>&1 || true
  groupdel pianobox-audio >/dev/null 2>&1 || true
fi

printf 'PianoBox has been removed.\n'
if [[ $keep_data == yes && -d $state ]]; then
  printf 'User data was kept in %s.\n' "$state"
  printf 'Delete it later with: sudo ./uninstall.sh --clear-data\n'
fi
