#!/usr/bin/env bash
set -euo pipefail

valid_port() {
  [[ $1 =~ ^[0-9]{1,5}$ ]] && (( 10#$1 >= 1 && 10#$1 <= 65535 ))
}

usage() {
  cat <<'EOF'
Usage: ./deploy.sh [--port PORT] [--new]
                   [--bluetooth|--no-bluetooth]
                   [--mdns|--no-mdns] [--pin|--no-pin] [user@host]

Copy this checkout to a running PianoBox and run the installer there.
Pass the box as user@host, or set $PIANOBOX_HOST.

  --port PORT  Hub HTTP port passed to the installer. Without it, the remote
               installer keeps its saved choice or asks on the first install.
  --new        Ask for the port and feature choices again, then rewrite the
               remote install.conf. User data is kept. The Hub PIN is kept.
  --bluetooth/--no-bluetooth
               Enable or disable Bluetooth support in the remote installer.
  --mdns/--no-mdns
               Enable or disable Avahi/mDNS discovery in the remote installer.
  --pin        Ask for a new Hub PIN on the remote box.
  --no-pin     Remove the Hub PIN on the remote box.
EOF
}

port=''
host=''
new_config=no
bluetooth_flag=''
mdns_flag=''
pin_flag=''
while (( $# )); do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --port)
      (( $# >= 2 )) || { usage >&2; exit 2; }
      port=$2
      valid_port "$port" || {
        printf 'deploy: --port must be an integer from 1 to 65535.\n' >&2
        exit 2
      }
      shift 2
      ;;
    --port=*)
      port=${1#*=}
      valid_port "$port" || {
        printf 'deploy: --port must be an integer from 1 to 65535.\n' >&2
        exit 2
      }
      shift
      ;;
    --new) new_config=yes; shift ;;
    --bluetooth) bluetooth_flag=' --bluetooth'; shift ;;
    --no-bluetooth) bluetooth_flag=' --no-bluetooth'; shift ;;
    --mdns) mdns_flag=' --mdns'; shift ;;
    --no-mdns) mdns_flag=' --no-mdns'; shift ;;
    --pin)
      [[ $pin_flag != ' --no-pin' ]] || { printf 'deploy: choose --pin or --no-pin, not both.\n' >&2; exit 2; }
      pin_flag=' --pin'; shift ;;
    --no-pin)
      [[ $pin_flag != ' --pin' ]] || { printf 'deploy: choose --pin or --no-pin, not both.\n' >&2; exit 2; }
      pin_flag=' --no-pin'; shift ;;
    -*)
      usage >&2
      exit 2
      ;;
    *)
      [[ -z $host ]] || { usage >&2; exit 2; }
      host=$1
      shift
      ;;
  esac
done
if [[ -n $port ]]; then port=$((10#$port)); fi
host=${host:-${PIANOBOX_HOST:-}}
if [[ -z $host ]]; then
  printf 'deploy: pass user@host or set PIANOBOX_HOST, for example ./deploy.sh piano@debianbox.local\n' >&2
  exit 2
fi
install_args=''
if [[ -n $port ]]; then install_args=" --port $port"; fi
if [[ $new_config == yes ]]; then install_args+=' --new'; fi
install_args+=$bluetooth_flag
install_args+=$mdns_flag
install_args+=$pin_flag
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
remote=/tmp/pianobox-deploy-$$
active=1

cleanup() {
  if (( active )); then
    ssh "$host" "rm -rf -- '$remote'" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT INT TERM

printf 'Deploying PianoBox to %s…\n' "$host"
# --no-xattrs keeps macOS xattrs from becoming LIBARCHIVE.xattr pax headers,
# which GNU tar on the Pi warns about (and ignores anyway).
COPYFILE_DISABLE=1 tar -C "$project" -czf - --no-xattrs \
  --exclude='hub/client/node_modules' --exclude='hub/client/dist' \
  --exclude='__pycache__' --exclude='*.pyc' --exclude='.DS_Store' --exclude='._*' \
  install.sh VERSION deploy engine hub assets LICENSE THIRD_PARTY_NOTICES.md FEATURES.md \
  | ssh "$host" "rm -rf -- '$remote' && mkdir -m 700 -- '$remote' && tar -xzf - -C '$remote'"

printf 'Running the installer…\n'
status=0
ssh -t "$host" "cd '$remote' && sudo ./install.sh$install_args; status=\$?; cd /; rm -rf -- '$remote'; exit \$status" \
  || status=$?
active=0

if (( status == 0 )); then
  printf '\nDeployment complete.\n'
else
  printf '\nDeployment failed with status %s.\n' "$status" >&2
fi
exit "$status"
