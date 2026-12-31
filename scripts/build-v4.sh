#!/usr/bin/env bash
# Build MS-DOS 4.0 from v4.0/src with its original tools, inside DOSBox.
#
#   scripts/build-v4.sh [output-directory]      (default: build/v4.0)
#
# The output directory receives bin/ (the files listed in CPY.BAT),
# msboot.bin and build.log. The source tree itself is never written to.
# Requires: git, dosbox.
set -euo pipefail

cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
repo=$PWD
out=${1:-build/v4.0}
limit=${BUILD_TIMEOUT:-1800}

command -v dosbox >/dev/null || { echo "dosbox is not installed" >&2; exit 1; }

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/d"

# Export the working tree, uncommitted changes included, through a throwaway
# index: this applies .gitattributes, so the build always gets CRLF files even
# if the checkout still has LF ones.
export GIT_INDEX_FILE=$work/index
git read-tree HEAD
git -c core.safecrlf=false add -A v4.0/src
git ls-files -z v4.0/src | git checkout-index -z --stdin --prefix="$work/export/"
unset GIT_INDEX_FILE
mv "$work/export/v4.0/src" "$work/d/SRC"

cat > "$work/dosbox.conf" <<CONF
[sdl]
output=surface
[dosbox]
memsize=16
[cpu]
core=auto
cycles=max
[autoexec]
mount d "$work/d"
d:
mkdir \\out
cd \\src
call setenv.bat
nmake > d:\\build.log
if errorlevel 1 goto end
call cpy.bat d:\\out > d:\\cpy.log
:end
exit
CONF

echo "Building MS-DOS 4.0 (this takes several minutes)..."
status=0
SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy \
    timeout "$limit" dosbox -conf "$work/dosbox.conf" > "$work/dosbox.log" 2>&1 || status=$?

mkdir -p "$out/bin"
log=$out/build.log
rm -f "$log" "$out/msboot.bin"
find "$out/bin" -maxdepth 1 -type f -delete
if [ ! -f "$work/d/BUILD.LOG" ]; then
    cat "$work/dosbox.log" >&2
    echo "DOSBox did not run the build (exit status $status)" >&2
    exit 1
fi
tr -d '\r' < "$work/d/BUILD.LOG" > "$log"

fail() { echo "BUILD FAILED: $1" >&2; echo "--- end of $log" >&2; tail -n 30 "$log" >&2; exit 1; }

[ "$status" -ne 124 ] || fail "no result after ${limit}s"
[ "$status" -eq 0 ] || fail "DOSBox exited with status $status"
if grep -aE '(error|fatal error) [A-Z][0-9]+:|Can not find .* in index file' "$log" >&2; then
    fail "errors reported by the tools"
fi

# Every file that CPY.BAT collects must exist and not be empty.
missing=
while read -r name; do
    if [ -s "$work/d/OUT/$name" ]; then cp "$work/d/OUT/$name" "$out/bin/"; else missing+=" $name"; fi
done < <(tr -d '\r' < "$work/d/SRC/CPY.BAT" | awk 'tolower($1)=="copy" {n=split($2,p,"\\"); print toupper(p[n])}')
[ -z "$missing" ] || fail "missing files:$missing"

# MSBOOT.BIN is an image of memory from 0; the boot sector sits at 7C00h.
dd if="$work/d/SRC/BOOT/MSBOOT.BIN" of="$out/msboot.bin" bs=512 skip=62 count=1 status=none

echo "OK: $(find "$out/bin" -type f | wc -l) files in $out/bin"
