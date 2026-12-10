#!/usr/bin/env bash
set -euo pipefail
umask 022

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
destination=$1
cache=$2
version=24.23.0
case "$(uname -m)" in
  x86_64)
    arch=x64
    checksum=2fc22187ff0f84142061112bb34fa8e1f5161172f0735b8aa98ba45917fa2369
    ;;
  aarch64)
    arch=arm64
    checksum=2887a787e600588c0bac69748f8544b5627aff1e6957634225e6f59940297d7b
    ;;
  *) printf 'Unsupported Node build architecture.\n' >&2; exit 1 ;;
esac
archive=node-v$version-linux-$arch.tar.xz
node_cache=$cache/node
cached=$node_cache/$archive
install -d -- "$node_cache"

work=$(mktemp -d /tmp/pianobox-client.XXXXXXXX)
download=
cleanup() {
  rm -rf -- "$work"
  if [[ -n $download ]]; then rm -f -- "$download"; fi
}
trap cleanup EXIT

verified() {
  printf '%s  %s\n' "$checksum" "$1" | sha256sum --check --status
}
if [[ ! -f $cached ]] || ! verified "$cached"; then
  download=$(mktemp "$node_cache/.node.XXXXXXXX")
  curl --fail --silent --show-error --location --retry 3 \
    "https://nodejs.org/dist/v$version/$archive" --output "$download"
  verified "$download" || { printf 'Node toolchain checksum mismatch.\n' >&2; exit 1; }
  mv -f -- "$download" "$cached"
  download=
fi

mkdir -- "$work/node" "$work/client" "$work/npm-cache"
tar -xJf "$cached" -C "$work/node" --strip-components=1 --no-same-owner
cp -- "$project/hub/client/"{package.json,package-lock.json,tsconfig.json,vite.config.ts,svelte.config.js,index.html} "$work/client/"
cp -R -- "$project/hub/client/src" "$work/client/"
run=()
if (( EUID == 0 )); then
  chown nobody -- "$work" "$work/npm-cache"
  chown -R nobody -- "$work/client"
  run=(/usr/sbin/runuser -u nobody --)
fi
build_log=$work/build.log
if ! (
  cd "$work/client"
  export PATH="$work/node/bin:/usr/bin:/bin"
  export npm_config_cache="$work/npm-cache"
  "${run[@]}" npm ci --no-audit --no-fund
  "${run[@]}" npm run build
) >"$build_log" 2>&1; then
  tail -n 80 "$build_log" >&2
  exit 1
fi
dist=$work/client/dist
[[ -s $dist/index.html && -d $dist/assets ]]
# The browser bundle should contain only regular files and directories.
[[ -z $(find "$dist" ! -type d ! -type f -print -quit) ]]
# Record an actual JavaScript entry so activation can verify static delivery.
entry=$(sed -n 's/.*src="\(\/assets\/[^"]*\.js\)".*/\1/p' "$dist/index.html" | head -n 1)
[[ -n $entry && -s $dist$entry ]]
install -d -- "$destination"
cp -R -- "$dist" "$destination/"
printf '%s\n' "$entry" >"$destination/entry"
