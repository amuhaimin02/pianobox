#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
stage=$(realpath -- "$1")
version=1.2.3
checksum=ae1a0ea014eae9923b2b8e7b90d35dcebc309301fd82abaf13cbb55f01581c76
url="https://github.com/sfztools/sfizz-ui/releases/download/$version/sfizz-$version.tar.gz"
jobs=$(nproc)
if (( jobs > 4 )); then jobs=4; fi
# Keep low-memory ARM boards from running out of RAM while compiling sfizz.
memory_kb=$(awk '/MemTotal/ {print $2}' /proc/meminfo 2>/dev/null || printf '0')
if (( memory_kb > 0 && memory_kb < 3 * 1024 * 1024 && jobs > 1 )); then
  jobs=1
elif (( memory_kb > 0 && memory_kb < 6 * 1024 * 1024 && jobs > 2 )); then
  jobs=2
fi

# Finished dependency builds persist between installs. Only a change to the
# pinned archive, the flags, or the project's native sources causes compilation;
# otherwise the previous results are reused.
cache=${PIANOBOX_CACHE:-}
if [[ -z $cache ]]; then
  if (( EUID == 0 )); then
    cache=/var/cache/pianobox
  else
    cache=${XDG_CACHE_HOME:-$HOME/.cache}/pianobox
  fi
fi
install -d -- "$cache"
exec 8>"$cache/.lock"
flock 8
rm -rf -- "$cache"/tmp.* "$cache"/downloads/.download.*

# The key covers everything the sampler build depends on, so a stale SDK is
# never reused after any of those inputs change.
sfizz_flags=(
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_POLICY_VERSION_MINIMUM=3.5
  -DSFIZZ_JACK=OFF -DSFIZZ_RENDER=ON -DSFIZZ_SHARED=ON
  -DSFIZZ_USE_SNDFILE=ON -DENABLE_LTO=OFF
  -DPLUGIN_LV2=OFF -DPLUGIN_VST3=OFF -DPLUGIN_AU=OFF -DPLUGIN_LV2_UI=OFF
)
sfizz_key=$(
  {
    printf 'sfizz %s %s\n' "$version" "$checksum"
    printf 'arch %s\n' "$(uname -m)"
    printf '%s\n' "${sfizz_flags[@]}"
  } | sha256sum | cut -c1-16
)
sfizz_sdk="$cache/sfizz-$version-$sfizz_key"

if [[ -x $sfizz_sdk/bin/sfizz_render && -e $sfizz_sdk/lib/libsfizz.so && -f $sfizz_sdk/.complete ]]; then
  printf 'Using the cached sfizz %s build.\n' "$version"
else
  downloads=$cache/downloads
  archive=$downloads/sfizz-$version-$checksum.tar.gz
  install -d -- "$downloads"
  if [[ ! -f $archive ]] || ! printf '%s  %s\n' "$checksum" "$archive" | sha256sum --check --status; then
    printf 'Downloading sfizz %s…\n' "$version"
    temporary=$downloads/.download.${version}.$$
    curl --fail --silent --show-error --location --retry 3 --output "$temporary" "$url"
    printf '%s  %s\n' "$checksum" "$temporary" | sha256sum --check --status
    chmod 0644 -- "$temporary"
    mv -f -- "$temporary" "$archive"
  fi

  printf 'Building sfizz %s…\n' "$version"
  work=$(mktemp -d "$cache/tmp.XXXXXXXX")
  trap 'rm -rf -- "$work"' EXIT
  python3 - "$archive" "$work" <<'PYEXTRACT'
import sys
import tarfile

with tarfile.open(sys.argv[1], "r:gz") as release:
    try:
        release.extractall(sys.argv[2], filter="data")
    except TypeError:
        # Python 3.11 and older do not support the PEP 706 filter argument.
        release.extractall(sys.argv[2])
PYEXTRACT
  source="$work/sfizz-$version"
  prefix="$work/prefix"
  build_log="$work/build.log"
  if ! {
    cmake -S "$source" -B "$work/sfizz" "${sfizz_flags[@]}" -DCMAKE_INSTALL_PREFIX="$prefix" &&
    cmake --build "$work/sfizz" --parallel "$jobs" &&
    cmake --install "$work/sfizz"
  } >"$build_log" 2>&1; then
    tail -n 80 "$build_log" >&2
    exit 1
  fi
  # Keep the engine licenses beside the SDK so a cached build stays
  # self-contained for the staging steps below.
  install -d -- "$prefix/licenses/sfizz"
  while IFS= read -r -d '' license; do
    relative=${license#"$source/"}
    install -D -m 0644 -- "$license" "$prefix/licenses/sfizz/$relative"
  done < <(find "$source" -type f \( -name 'LICENSE*' -o -name 'COPYING*' \) -print0)
  touch -- "$prefix/.complete"
  rm -rf -- "$sfizz_sdk"
  mv -- "$prefix" "$sfizz_sdk"
  trap - EXIT
  rm -rf -- "$work"
fi

printf 'Building the engine…\n'
project_key=$(printf '%s\n' "$project" | sha256sum | cut -c1-12)
engine_build="$cache/engine-$sfizz_key-$project_key"
build_log=$cache/tmp.engine.log
if ! {
  cmake -S "$project/engine" -B "$engine_build" -DCMAKE_PREFIX_PATH="$sfizz_sdk" \
    -DCMAKE_BUILD_TYPE=Release &&
  cmake --build "$engine_build" --parallel "$jobs" &&
  cmake --install "$engine_build" --prefix "$stage"
} >"$build_log" 2>&1; then
  tail -n 80 "$build_log" >&2
  exit 1
fi
rm -f -- "$build_log"

# Drop dependency builds this source no longer uses.
for entry in "$cache"/sfizz-* "$cache"/engine-* "$cache"/audio-*; do
  if [[ -e $entry && $entry != "$sfizz_sdk" && $entry != "$engine_build" ]]; then
    rm -rf -- "$entry"
  fi
done
if [[ -d $cache/downloads ]]; then
  find "$cache/downloads" -maxdepth 1 -type f ! -name "sfizz-$version-$checksum.tar.gz" -delete
fi

install -d -- "$stage/"{assets,hub,lib,licenses,units}
install -m 0755 -- "$sfizz_sdk/bin/sfizz_render" "$stage/bin/"
install -m 0755 -- "$project/deploy/bluetooth_agent.py" "$stage/bin/pianobox-bluetooth-agent"
cp -a -- "$sfizz_sdk/lib/"libsfizz.so* "$stage/lib/"
install -m 0644 -- "$project/assets/"cue_{info,success,error}.wav "$stage/assets/"
install -m 0644 -- "$project/assets/Metronomes.zip" "$stage/assets/"
install -m 0644 -- "$project/deploy/"*.service "$stage/units/"
install -m 0644 -- "$project/deploy/pianobox-polkit.rules" "$stage/units/"
install -m 0644 -- "$project/deploy/bluealsa-pianobox.conf" "$stage/units/"
install -m 0644 -- "$project/deploy/pianobox-bt.conf" "$stage/units/"
install -m 0644 -- "$project/LICENSE" "$project/THIRD_PARTY_NOTICES.md" "$stage/licenses/"
while IFS= read -r -d '' license; do
  relative=${license#"$sfizz_sdk/licenses/sfizz/"}
  install -D -m 0644 -- "$license" "$stage/licenses/sfizz/$relative"
done < <(find "$sfizz_sdk/licenses/sfizz" -type f -print0)
cp -R -- "$project/hub/"{api,runtime,wsgi.py} "$stage/hub/"
printf 'Building the Hub client…\n'
bash "$project/deploy/build-client.sh" "$stage/hub/client" "$cache"
mv -- "$stage/hub/client/dist/.vite/license.md" "$stage/licenses/hub-client.md"
rmdir -- "$stage/hub/client/dist/.vite"
find "$stage/hub" -type d -name __pycache__ -prune -exec rm -rf -- {} +
install -m 0644 -- "$project/VERSION" "$stage/"
"$stage/bin/pianobox-engine" --check
"$stage/bin/sfizz_render" --help >/dev/null
