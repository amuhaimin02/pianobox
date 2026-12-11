#!/usr/bin/env bash
set -euo pipefail
umask 022

fail() { printf 'PianoBox: %s\n' "$*" >&2; exit 1; }

valid_port() {
  [[ $1 =~ ^[0-9]{1,5}$ ]] && (( 10#$1 >= 1 && 10#$1 <= 65535 ))
}

usage() {
  cat <<'EOF'
Usage: sudo ./install.sh [--port PORT] [--new]
                         [--bluetooth|--no-bluetooth]
                         [--mdns|--no-mdns] [--pin|--no-pin]

Install or update PianoBox from this source folder.

  --port PORT       Hub HTTP port from 1 to 65535. The first interactive
                    install asks for it, defaulting to 80; later runs reuse
                    the saved choice unless this option is given.
  --new             Forget the saved port and feature choices, ask again, and
                    rewrite /etc/pianobox/install.conf. User data is kept.
                    The Hub PIN is kept; use --pin or --no-pin to change it.
  --bluetooth       Install and configure Bluetooth audio and MIDI.
  --no-bluetooth    Do not install or configure Bluetooth.
  --mdns            Publish the Hub as <hostname>.local with Avahi.
  --no-mdns         Do not install or configure Avahi.
  --pin             Ask for a new 4-8 digit Hub PIN and require sign-in.
  --no-pin          Remove the Hub PIN and allow access without sign-in.
EOF
}

port_override=''
new_config=no
bluetooth_override=''
mdns_override=''
pin_action=''
while (( $# )); do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --port)
      (( $# >= 2 )) || fail '--port needs a value.'
      port_override=$2
      valid_port "$port_override" || fail 'The Hub port must be an integer from 1 to 65535.'
      shift 2
      ;;
    --port=*)
      port_override=${1#*=}
      valid_port "$port_override" || fail 'The Hub port must be an integer from 1 to 65535.'
      shift
      ;;
    --new) new_config=yes; shift ;;
    --bluetooth) bluetooth_override=1; shift ;;
    --no-bluetooth) bluetooth_override=0; shift ;;
    --mdns) mdns_override=1; shift ;;
    --no-mdns) mdns_override=0; shift ;;
    --pin)
      [[ $pin_action != clear ]] || fail 'Choose --pin or --no-pin, not both.'
      pin_action=set
      shift
      ;;
    --no-pin)
      [[ $pin_action != set ]] || fail 'Choose --pin or --no-pin, not both.'
      pin_action=clear
      shift
      ;;
    *) fail 'Use --help for options.' ;;
  esac
done
if [[ -n ${PIANOBOX_PORT:-} && -z $port_override ]]; then
  port_override=$PIANOBOX_PORT
fi
if [[ -n $port_override ]]; then
  valid_port "$port_override" || fail 'The Hub port must be an integer from 1 to 65535.'
  port_override=$((10#$port_override))
fi

(( EUID == 0 )) || fail 'Run sudo ./install.sh.'
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
prefix=/opt/pianobox
state=/var/lib/pianobox
install_config=/etc/pianobox/install.conf
pin_file=/etc/pianobox/pin
saved_port=''
saved_bluetooth=''
saved_mdns=''
config_present=no
if [[ -r $install_config ]]; then
  config_present=yes
  saved_port=$(sed -n 's/^PIANOBOX_PORT=\([0-9]\{1,\}\)$/\1/p' "$install_config" | tail -n 1)
  saved_bluetooth=$(sed -n 's/^PIANOBOX_BLUETOOTH=\([01]\)$/\1/p' "$install_config" | tail -n 1)
  saved_mdns=$(sed -n 's/^PIANOBOX_MDNS=\([01]\)$/\1/p' "$install_config" | tail -n 1)
  if [[ -n $saved_port ]]; then
    if valid_port "$saved_port"; then
      saved_port=$((10#$saved_port))
    else
      printf 'PianoBox: ignoring an invalid Hub port in %s.\n' "$install_config" >&2
      saved_port=''
    fi
  fi
fi
reuse_config=$config_present
if [[ $new_config == yes ]]; then reuse_config=no; fi
if [[ $reuse_config == yes && (-z $saved_port || -z $saved_bluetooth || -z $saved_mdns) ]]; then
  fail 'The saved install configuration is incomplete. Run sudo ./install.sh --new.'
fi
interactive=no
if [[ -t 0 ]]; then interactive=yes; fi
units=(pianobox-engine.service pianobox-worker.service pianobox-hub.service)
bluetooth_units=(pianobox-bluetooth-agent.service pianobox-bluetooth-setup.service)
all_units=("${units[@]}" "${bluetooth_units[@]}")
source /etc/os-release
case "$ID:${VERSION_ID:-}" in
  debian:12|debian:13|raspbian:12|raspbian:13|ubuntu:24.04|ubuntu:26.04) ;;
  *) fail "Supported systems are Debian 12 or 13, Raspberry Pi OS 64-bit, and Ubuntu 24.04 or 26.04 LTS." ;;
esac
case "$(dpkg --print-architecture)" in
  amd64|arm64) ;;
  *) fail 'This release requires a 64-bit x86-64 or ARM system. Use a 64-bit OS.' ;;
esac
[[ -d /run/systemd/system ]] || fail 'PianoBox needs a running systemd.'

exec 9>/run/lock/pianobox-install
flock -n 9 || fail 'Another PianoBox install is running.'

manage_services() {
  command systemctl "$@" 9>&-
}

run_setup() {
  runuser -u pianobox-hub -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$1/hub" \
    /usr/bin/python3 -m runtime.state "${@:2}"
}

initialize_alsa_master() {
  local output card control
  if ! output=$(PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$release/hub" /usr/bin/python3 - <<'PY'
from runtime.engine_service import default_output, playback_outputs

output = default_output(playback_outputs())
if output and not output["hdmi"]:
    print(output["id"])
PY
  ); then
    printf 'PianoBox: could not detect an output for ALSA Master setup.\n' >&2
    return
  fi
  [[ $output == hw:CARD=*,DEV=* ]] || return 0
  card=${output#hw:CARD=}
  card=${card%,DEV=*}
  control=$(LC_ALL=C amixer -D "hw:$card" sget Master 2>/dev/null) || return 0
  [[ $control == *' pvolume'* ]] || return 0
  if amixer -q -D "hw:$card" sset Master playback 100% && alsactl store "$card"; then
    printf 'Set ALSA Master playback volume to 100%% on %s.\n' "$card"
  else
    printf 'PianoBox: could not set and save ALSA Master on %s.\n' "$card" >&2
  fi
}

extract_metronome_samples() {
  local release=$1 archive=$1/assets/Metronomes.zip destination=$1/assets/metronomes count
  [[ -f $archive ]] || fail 'The metronome sample archive is missing from the release.'
  python3 - "$archive" "$destination" <<'PY'
import pathlib
import sys
import zipfile

archive = pathlib.Path(sys.argv[1])
destination = pathlib.Path(sys.argv[2])
try:
    with zipfile.ZipFile(archive) as bundle:
        samples = [entry for entry in bundle.infolist()
                   if not entry.is_dir() and entry.filename.lower().endswith(".wav")]
        if len(samples) != 120:
            raise SystemExit(f"Metronomes.zip has {len(samples)} samples; expected 120.")
        destination.mkdir(parents=True, exist_ok=True)
        for entry in samples:
            name = pathlib.PurePosixPath(entry.filename).name
            if not name or name in (".", ".."):
                raise SystemExit("Metronomes.zip has an invalid sample name.")
            target = destination / name
            target.write_bytes(bundle.read(entry))
            target.chmod(0o644)
except (OSError, zipfile.BadZipFile) as error:
    raise SystemExit(f"Cannot extract the metronome samples: {error}")
PY
  count=$(find "$destination" -maxdepth 1 -type f -name '*.wav' | wc -l)
  (( count == 120 )) || fail 'The metronome sample archive is incomplete.'
}

hub_ready() {
  local port=$1 unit asset
  for unit in "${units[@]}"; do
    manage_services is-active --quiet "$unit" || return 1
  done
  [[ -r $prefix/current/hub/client/entry ]] || return 1
  IFS= read -r asset <"$prefix/current/hub/client/entry" || return 1
  [[ $asset == /assets/*.js ]] || return 1
  curl --silent --fail --max-time 1 "http://127.0.0.1:$port/" >/dev/null &&
    curl --silent --fail --max-time 1 "http://127.0.0.1:$port$asset" >/dev/null &&
    curl --silent --fail --max-time 1 "http://127.0.0.1:$port/api/health" >/dev/null
}

valid_mdns_label() {
  [[ $1 =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$ ]]
}

mdns_host_name() {
  local name
  name=$(busctl --timeout=2 call org.freedesktop.Avahi / org.freedesktop.Avahi.Server GetHostName 2>/dev/null |
    sed -n 's/^s "\(.*\)"$/\1/p')
  if [[ -z $name ]]; then
    name=$(sed -n 's/^[[:space:]]*host-name[[:space:]]*=[[:space:]]*\([^[:space:]]\{1,\}\).*/\1/p' \
      /etc/avahi/avahi-daemon.conf 2>/dev/null | tail -n 1)
  fi
  [[ -n $name ]] || name=$(hostname -s)
  name=${name%.}
  name=${name%.local}
  printf '%s' "$name"
}

# Set a key in avahi-daemon.conf, inserting it after an anchor key from the
# same section when the key is absent.
set_avahi_setting() {
  local file=$1 key=$2 value=$3 anchor=$4
  if grep -qE "^[#[:space:]]*$key=" "$file"; then
    sed -i -E "s|^[#[:space:]]*$key=.*|$key=$value|" "$file"
  else
    sed -i "/^$anchor=/a $key=$value" "$file"
  fi
}

print_addresses() {
  local port=$1 mdns=$2 local_name system_name address suffix
  if (( port == 80 )); then suffix=''; else suffix=":$port"; fi
  if (( mdns )); then
    local_name=$(mdns_host_name)
    system_name=$(hostname -s)
    if valid_mdns_label "$local_name"; then
      printf 'PianoBox Hub is ready at http://%s.local%s\n' "$local_name" "$suffix"
      if [[ ${local_name,,} != "${system_name,,}" ]]; then
        printf 'Note: Avahi publishes %s.local, but this machine is named %s. Restart avahi-daemon after changing the hostname.\n' \
          "$local_name" "$system_name"
      fi
    else
      printf 'PianoBox cannot publish "%s" as an mDNS name; use a LAN address below.\n' "$local_name" >&2
    fi
  else
    printf 'mDNS discovery is disabled; use a LAN address below.\n'
  fi
  for address in $(hostname -I); do
    if [[ $address =~ ^[0-9.]+$ ]]; then printf 'LAN address: http://%s%s\n' "$address" "$suffix"; fi
  done
}

ask_boolean() {
  local question=$1 default=$2 answer suffix
  if [[ $interactive == no ]]; then
    printf '%s' "$default"
    return
  fi
  if (( default )); then suffix='[Y/n]'; else suffix='[y/N]'; fi
  while true; do
    read -r -p "$question $suffix " answer || fail 'No answer was entered.'
    answer=${answer//[[:space:]]/}
    case "${answer,,}" in
      '') printf '%s' "$default"; return ;;
      y|yes) printf '1'; return ;;
      n|no) printf '0'; return ;;
    esac
    printf 'Enter yes or no.\n' >&2
  done
}

ask_pin() {
  local pin confirm
  [[ $interactive == yes ]] || \
    fail 'Setting a Hub PIN requires an interactive terminal. Run sudo ./install.sh --pin from a terminal.'
  while true; do
    read -r -s -p 'New Hub PIN (4-8 digits): ' pin || fail 'No PIN was entered.'
    printf '\n' >&2
    if [[ ! $pin =~ ^[0-9]{4,8}$ ]]; then
      printf 'Enter 4 to 8 digits.\n' >&2
      continue
    fi
    read -r -s -p 'Confirm Hub PIN: ' confirm || fail 'No PIN confirmation was entered.'
    printf '\n' >&2
    if [[ $pin == "$confirm" ]]; then
      printf '%s' "$pin"
      return
    fi
    printf 'The PINs do not match. Try again.\n' >&2
  done
}

fingerprint=$(cd "$project" &&
  find install.sh VERSION deploy engine hub assets \
    \( -path hub/client/node_modules -o -path hub/client/dist -o -name __pycache__ \) -prune -o \
    -type f ! -name '*.pyc' ! -name '.DS_Store' -print0 |
    sort -z | xargs -0 sha256sum | sha256sum)

if [[ -n $port_override ]]; then
  port=$port_override
elif [[ $reuse_config == yes && -n $saved_port ]]; then
  port=$saved_port
else
  port=80
  if [[ $interactive == yes ]]; then
    while true; do
      read -r -p "Hub port [$port]: " answer || fail 'No Hub port was entered.'
      answer=${answer//[[:space:]]/}
      if [[ -z $answer ]]; then
        break
      elif valid_port "$answer"; then
        port=$((10#$answer))
        break
      fi
      printf 'Enter a port from 1 to 65535, or press Enter for %s.\n' "$port" >&2
    done
  fi
fi

if [[ -n $bluetooth_override ]]; then
  bluetooth_enabled=$bluetooth_override
elif [[ $reuse_config == yes ]]; then
  bluetooth_enabled=$saved_bluetooth
else
  bluetooth_enabled=$(ask_boolean 'Bluetooth audio and MIDI support?' 1)
fi
if [[ -n $mdns_override ]]; then
  mdns_enabled=$mdns_override
elif [[ $reuse_config == yes ]]; then
  mdns_enabled=$saved_mdns
else
  mdns_enabled=$(ask_boolean 'Publish the Hub as <hostname>.local (Avahi/mDNS)?' 1)
fi

if [[ -z $pin_action && $config_present == no && $interactive == yes ]]; then
  if [[ $(ask_boolean 'Require a Hub PIN?' 0) == 1 ]]; then
    pin_action=set
  else
    pin_action=clear
  fi
fi
pin=''
if [[ $pin_action == set ]]; then
  pin=$(ask_pin)
fi

printf 'Hub port: %s\n' "$port"
if (( bluetooth_enabled )); then
  printf 'Bluetooth support: enabled\n'
else
  printf 'Bluetooth support: disabled\n'
fi
if (( mdns_enabled )); then
  printf 'mDNS discovery: enabled\n'
else
  printf 'mDNS discovery: disabled\n'
fi
if [[ $pin_action == set || (-z $pin_action && -s $pin_file) ]]; then
  printf 'Hub PIN: enabled\n'
else
  printf 'Hub PIN: disabled\n'
fi

if [[ $new_config == no && -z $pin_action && -n $saved_port && $port == "$saved_port" &&
      $bluetooth_enabled == "$saved_bluetooth" && $mdns_enabled == "$saved_mdns" ]] &&
   [[ -r $prefix/current/SOURCE.sha256 ]] &&
   [[ $(cat "$prefix/current/SOURCE.sha256") == "$fingerprint" ]] &&
   hub_ready "$saved_port"; then
  printf 'This PianoBox version is already running.\n'
  print_addresses "$saved_port" "$mdns_enabled"
  exit 0
fi

source "$project/deploy/dependencies.sh"
packages=("${pianobox_packages[@]}")
if (( bluetooth_enabled )); then packages+=("${pianobox_bluetooth_packages[@]}"); fi
if (( mdns_enabled )); then packages+=("${pianobox_mdns_packages[@]}"); fi
missing=()
for package in "${packages[@]}"; do
  if [[ $(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true) != installed ]]; then
    missing+=("$package")
  fi
done
if (( ${#missing[@]} )); then
  apt-get update 9>&-
  if [[ $ID == ubuntu ]] && ! apt-cache show x42-plugins >/dev/null 2>&1; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends software-properties-common 9>&-
    add-apt-repository -y universe 9>&-
    apt-get update 9>&-
  fi
  DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-remove "${missing[@]}" 9>&-
fi
command -v python3 >/dev/null 2>&1 || fail 'Python 3 is required.'

if [[ $port != ${saved_port:-} ]] ||
   ! manage_services is-active --quiet pianobox-hub.service; then
  if ! python3 - "$port" <<'PY'
import socket
import sys

sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    sock.bind(("::", int(sys.argv[1])))
except OSError:
    sys.exit(1)
finally:
    sock.close()
PY
  then
    fail "Port $port is already in use. Choose another port with --port."
  fi
fi

getent group pianobox >/dev/null || groupadd --system pianobox
for user in pianobox-engine pianobox-hub; do
  if ! id "$user" >/dev/null 2>&1; then
    useradd --system --gid pianobox --home-dir /nonexistent --shell /usr/sbin/nologin "$user"
  fi
  [[ $(id -gn "$user") == pianobox ]] || fail "Unexpected primary group for $user."
done
# BlueALSA allows the audio group to use its D-Bus service, so make the
# membership visible to NSS in addition to the service's supplementary group.
usermod -aG audio pianobox-engine
# pianobox-hub.service names this group even when Bluetooth is disabled, and
# systemd refuses to start a unit whose supplementary group does not exist.
getent group bluetooth >/dev/null || groupadd --system bluetooth
if (( bluetooth_enabled )); then
  usermod -aG bluetooth pianobox-hub
  usermod -aG bluetooth pianobox-engine
else
  gpasswd -d pianobox-hub bluetooth >/dev/null 2>&1 || true
  gpasswd -d pianobox-engine bluetooth >/dev/null 2>&1 || true
fi
install -d -m 0755 -- "$prefix/releases" "$state"
install -d -m 2750 -o pianobox-hub -g pianobox -- "$state/shared" "$state/libraries" "$state/tracks"
install -d -m 2770 -o pianobox-hub -g pianobox -- "$state/recordings"
install -d -m 0700 -o pianobox-hub -g pianobox -- "$state/private"

stage=$(mktemp -d "$prefix/releases/.stage.XXXXXXXX")
backup=$(mktemp -d)
previous=$(readlink -- "$prefix/current" || true)
engine_was_ready=no
[[ ! -S /run/pianobox-engine/control.sock ]] || engine_was_ready=yes
switched=no
updating_services=no
services_stopped=no
release=''
avahi=/etc/avahi/services/pianobox.service
old_avahi=/etc/avahi/services/pianobox-v1.service
avahi_config=/etc/avahi/avahi-daemon.conf
polkit_rule=/etc/polkit-1/rules.d/50-pianobox.rules
bluealsa_dropin=/etc/systemd/system/bluealsa.service.d/pianobox.conf
alsa_config=/etc/alsa/conf.d/90-pianobox-bt.conf
bluetooth_main=/etc/bluetooth/main.conf
bluetooth_dropin=/etc/systemd/system/bluetooth.service.d/pianobox.conf
restore_db() {
  if [[ -f $backup/hub.db ]]; then
    rm -f -- "$state/private/hub.db-wal" "$state/private/hub.db-shm"
    install -o pianobox-hub -g pianobox -m 0600 -- "$backup/hub.db" "$state/private/hub.db"
  fi
}

rollback() {
  local exit_status=$?
  trap - EXIT
  if (( exit_status != 0 )) && [[ $updating_services == no && $services_stopped == yes ]]; then
    printf 'State setup failed. Restoring the previous PianoBox state.\n' >&2
    restore_db
    for unit in "${units[@]}"; do
      manage_services start "$unit" || printf 'The previous services could not be restarted.\n' >&2
    done
  fi
  if (( exit_status != 0 )) && [[ $updating_services == yes ]]; then
    printf 'Activation failed. Restoring the previous PianoBox release.\n' >&2
    manage_services stop "${all_units[@]}" || true
    restore_db
    if [[ $switched == yes ]]; then
      if [[ -n $previous ]]; then
        ln -s -- "$previous" "$stage/previous"
        mv -Tf -- "$stage/previous" "$prefix/current"
      else
        rm -f -- "$prefix/current"
      fi
    fi
    for unit in "${all_units[@]}"; do
      if [[ -f $backup/$unit ]]; then
        install -m 0644 -- "$backup/$unit" "/etc/systemd/system/$unit"
      else
        manage_services disable "$unit" >/dev/null 2>&1 || true
        rm -f -- "/etc/systemd/system/$unit"
      fi
    done
    if [[ -f $backup/bluealsa-pianobox.conf ]]; then
      install -D -m 0644 -- "$backup/bluealsa-pianobox.conf" "$bluealsa_dropin"
    else
      rm -f -- "$bluealsa_dropin"
      rmdir -- "$(dirname -- "$bluealsa_dropin")" >/dev/null 2>&1 || true
    fi
    if [[ -f $backup/pianobox-bt.conf ]]; then
      install -D -m 0644 -- "$backup/pianobox-bt.conf" "$alsa_config"
    else
      rm -f -- "$alsa_config"
    fi
    if [[ -f $backup/avahi ]]; then
      install -m 0644 -- "$backup/avahi" "$avahi"
    else
      rm -f -- "$avahi"
    fi
    if [[ -f $backup/avahi-v1 ]]; then
      install -m 0644 -- "$backup/avahi-v1" "$old_avahi"
    else
      rm -f -- "$old_avahi"
    fi
    if [[ -f $backup/avahi-daemon.conf ]]; then
      install -m 0644 -- "$backup/avahi-daemon.conf" "$avahi_config"
    else
      rm -f -- "$avahi_config"
    fi
    if [[ -f $backup/install.conf ]]; then
      install -D -m 0644 -- "$backup/install.conf" "$install_config"
    else
      rm -f -- "$install_config"
      rmdir -- /etc/pianobox >/dev/null 2>&1 || true
    fi
    if [[ -f $backup/pin ]]; then
      install -D -m 0600 -o pianobox-hub -g pianobox -- "$backup/pin" "$pin_file"
    else
      rm -f -- "$pin_file"
    fi
    if [[ -f $backup/pianobox-polkit.rules ]]; then
      install -m 0644 -- "$backup/pianobox-polkit.rules" "$polkit_rule"
    else
      rm -f -- "$polkit_rule"
    fi
    if [[ -f $backup/bluetooth-main.conf ]]; then
      install -D -m 0644 -- "$backup/bluetooth-main.conf" "$bluetooth_main"
    fi
    if [[ -f $backup/bluetooth-pianobox.conf ]]; then
      install -D -m 0644 -- "$backup/bluetooth-pianobox.conf" "$bluetooth_dropin"
    else
      rm -f -- "$bluetooth_dropin"
      rmdir -- "$(dirname -- "$bluetooth_dropin")" >/dev/null 2>&1 || true
    fi
    manage_services daemon-reload || true
    manage_services restart bluetooth.service >/dev/null 2>&1 || true
    if [[ -n $previous ]]; then
      for unit in "${units[@]}"; do
        if [[ -f /etc/systemd/system/$unit ]]; then
          manage_services start "$unit" || printf 'The previous services could not be restarted.\n' >&2
        fi
      done
      manage_services start "${bluetooth_units[@]}" >/dev/null 2>&1 || true
    fi
  fi
  if (( exit_status != 0 )) && [[ -n $release ]]; then rm -rf -- "$release"; fi
  rm -rf -- "$stage" "$backup"
  exit "$exit_status"
}
trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

"$project/deploy/build.sh" "$stage"
printf '%s\n' "$fingerprint" >"$stage/SOURCE.sha256"
release="$prefix/releases/$(cat "$stage/VERSION")-$(date -u +%Y%m%dT%H%M%S)-${stage##*.}"
chmod 0755 -- "$stage"
# Move the payload while retaining the staging directory for the atomic symlink and rollback.
mkdir -m 0755 -- "$release"
mv -- "$stage/"* "$release/"
extract_metronome_samples "$release"
if [[ -n $previous ]]; then
  # Stop the database writers before initializing state so the rollback
  # snapshot is consistent.
  manage_services stop "${units[@]}" || true
  services_stopped=yes
fi
if [[ -f $state/private/hub.db ]]; then
  cp -- "$state/private/hub.db" "$backup/hub.db"
fi
run_setup "$release"

for unit in "${all_units[@]}"; do
  if [[ -f /etc/systemd/system/$unit ]]; then cp -- "/etc/systemd/system/$unit" "$backup/"; fi
done
if [[ -f $avahi ]]; then cp -- "$avahi" "$backup/avahi"; fi
if [[ -f $old_avahi ]]; then cp -- "$old_avahi" "$backup/avahi-v1"; fi
if [[ -f $avahi_config ]]; then cp -- "$avahi_config" "$backup/avahi-daemon.conf"; fi
if [[ -f $install_config ]]; then cp -- "$install_config" "$backup/install.conf"; fi
if [[ -f $pin_file ]]; then cp -- "$pin_file" "$backup/pin"; fi
if [[ -f $polkit_rule ]]; then cp -- "$polkit_rule" "$backup/pianobox-polkit.rules"; fi
if [[ -f $bluealsa_dropin ]]; then cp -- "$bluealsa_dropin" "$backup/bluealsa-pianobox.conf"; fi
if [[ -f $alsa_config ]]; then cp -- "$alsa_config" "$backup/pianobox-bt.conf"; fi
updating_services=yes
if [[ -f $bluetooth_main ]]; then cp -- "$bluetooth_main" "$backup/bluetooth-main.conf"; fi
if [[ -f $bluetooth_dropin ]]; then cp -- "$bluetooth_dropin" "$backup/bluetooth-pianobox.conf"; fi

printf '# Written by install.sh. Reconfigure with: sudo ./install.sh --new\nPIANOBOX_PORT=%s\nPIANOBOX_BLUETOOTH=%s\nPIANOBOX_MDNS=%s\n' \
  "$port" "$bluetooth_enabled" "$mdns_enabled" >"$backup/install.conf.new"
install -D -m 0644 -- "$backup/install.conf.new" "$install_config"

if [[ $pin_action == set ]]; then
  printf '%s\n' "$pin" >"$backup/pin.new"
  install -D -m 0600 -o pianobox-hub -g pianobox -- "$backup/pin.new" "$pin_file"
  runuser -u pianobox-hub -- /usr/bin/test -r "$pin_file" || fail 'The Hub cannot read the new PIN file.'
elif [[ $pin_action == clear ]]; then
  rm -f -- "$pin_file"
fi

bluetooth_was_configured=no
if [[ -f $bluealsa_dropin || -f $alsa_config || -f $bluetooth_dropin ]]; then
  bluetooth_was_configured=yes
fi
for unit in "${bluetooth_units[@]}"; do
  if [[ -f /etc/systemd/system/$unit ]]; then bluetooth_was_configured=yes; fi
done

ln -s -- "$release" "$stage/next"
mv -Tf -- "$stage/next" "$prefix/current"
switched=yes
for unit in "${units[@]}"; do
  install -m 0644 -- "$release/units/$unit" "/etc/systemd/system/$unit"
done

if (( mdns_enabled )); then
  install -D -m 0644 -- "$project/deploy/pianobox-avahi.xml" "$avahi"
  sed -i "s|<port>[0-9]\+</port>|<port>$port</port>|" "$avahi"
  rm -f -- "$old_avahi"
  # Publish over IPv4 only. Clients prefer the AAAA record when both exist,
  # and a stale IPv6 address makes <hostname>.local fail intermittently.
  # use-ipv6=no alone is not enough: Avahi would still publish AAAA records
  # over IPv4 unless publish-aaaa-on-ipv4 is also disabled.
  if [[ -f $avahi_config ]]; then
    set_avahi_setting "$avahi_config" use-ipv6 no use-ipv4
    set_avahi_setting "$avahi_config" publish-aaaa-on-ipv4 no publish-hinfo
  fi
else
  rm -f -- "$avahi" "$old_avahi"
fi

if (( bluetooth_enabled )); then
  for unit in "${bluetooth_units[@]}"; do
    install -m 0644 -- "$release/units/$unit" "/etc/systemd/system/$unit"
  done
  install -D -m 0644 -- "$release/units/bluealsa-pianobox.conf" "$bluealsa_dropin"
  install -D -m 0644 -- "$release/units/pianobox-bt.conf" "$alsa_config"
  # The hostname plugin would make laptop-based boxes advertise as computers;
  # set the speaker identity explicitly and keep BlueZ from overriding it.
  python3 "$project/deploy/bluetooth_config.py" "$bluetooth_main"
  install -D -m 0644 -- "$project/deploy/bluetooth-pianobox.conf" "$bluetooth_dropin"
else
  manage_services disable "${bluetooth_units[@]}" >/dev/null 2>&1 || true
  manage_services stop "${bluetooth_units[@]}" >/dev/null 2>&1 || true
  for unit in "${bluetooth_units[@]}"; do
    rm -f -- "/etc/systemd/system/$unit"
  done
  if [[ -f $bluealsa_dropin ]]; then
    rm -f -- "$bluealsa_dropin"
    rmdir -- "$(dirname -- "$bluealsa_dropin")" >/dev/null 2>&1 || true
    manage_services disable --now bluealsa.service >/dev/null 2>&1 || true
  fi
  rm -f -- "$alsa_config"
  if [[ -f $bluetooth_dropin ]]; then
    rm -f -- "$bluetooth_dropin"
    rmdir -- "$(dirname -- "$bluetooth_dropin")" >/dev/null 2>&1 || true
  fi
  if [[ -f $bluetooth_main ]]; then
    python3 "$project/deploy/bluetooth_config.py" --remove "$bluetooth_main" || \
      printf 'The BlueZ identity could not be removed from %s.\n' "$bluetooth_main" >&2
  fi
fi

install -D -m 0644 -- "$release/units/pianobox-polkit.rules" "$polkit_rule"

manage_services daemon-reload
if (( mdns_enabled )); then
  # Restart so Avahi picks up the current hostname and the new service file.
  manage_services enable avahi-daemon.service >/dev/null 2>&1 || true
  if ! manage_services restart avahi-daemon.service; then
    printf 'Avahi is unavailable. Use the LAN IP to open the Hub.\n' >&2
  fi
else
  # Avahi watches its service directory, but reload if it happens to be running.
  manage_services reload-or-restart avahi-daemon.service >/dev/null 2>&1 || true
fi
if (( bluetooth_enabled )); then
  manage_services enable bluetooth.service >/dev/null 2>&1 || true
  if manage_services restart bluetooth.service; then
    manage_services disable --now bluealsa-aplay.service >/dev/null 2>&1 || true
    manage_services enable bluealsa.service >/dev/null 2>&1 || true
    manage_services restart bluealsa.service >/dev/null 2>&1 || \
      printf 'BlueALSA could not be started. The Bluetooth page will show it as unavailable.\n' >&2
  else
    printf 'Bluetooth is unavailable. The Bluetooth page will show it as unavailable.\n' >&2
  fi
  for unit in "${bluetooth_units[@]}"; do
    manage_services enable "$unit" >/dev/null 2>&1 || true
  done
  manage_services restart "${bluetooth_units[@]}" >/dev/null 2>&1 || true
elif [[ $bluetooth_was_configured == yes ]]; then
  manage_services restart bluetooth.service >/dev/null 2>&1 || true
fi
manage_services restart "${units[@]}"
ready=no
for _ in {1..25}; do
  if hub_ready "$port" &&
     { [[ $engine_was_ready == no ]] || [[ -S /run/pianobox-engine/control.sock ]]; }; then
    ready=yes
    break
  fi
  sleep 1
done
[[ $ready == yes ]] || fail 'The new services did not become ready. Check their systemd journals.'
manage_services enable "${units[@]}"
if (( bluetooth_enabled )) && ! manage_services is-active --quiet pianobox-bluetooth-agent.service; then
  printf 'Bluetooth pairing is unavailable. Check pianobox-bluetooth-agent.service.\n' >&2
fi

# Keep one previous native release for quick recovery.
for candidate in "$prefix/releases/"*; do
  if [[ -d $candidate && $candidate != "$release" && $candidate != "$previous" ]]; then
    name=${candidate##*/}
    if [[ $name =~ ^[0-9.]+-[0-9]{8}T[0-9]{6}-[a-zA-Z0-9]+$ ]]; then rm -rf -- "$candidate"; fi
  fi
done
if [[ -d $state/samples ]]; then
  printf 'Existing sample archives in %s/samples are no longer used. Remove their entries from the Hub, re-import the archives, then delete the old folder.\n' "$state" >&2
fi
if [[ -z $previous && ! -f $backup/hub.db ]]; then
  initialize_alsa_master
fi
print_addresses "$port" "$mdns_enabled"
