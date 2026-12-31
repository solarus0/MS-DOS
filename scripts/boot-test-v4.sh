#!/usr/bin/env bash
# Boot the result of build-v4.sh from a 1.44 MB floppy in QEMU and run a few
# commands. Leaves the image in <build-directory>/msdos400.img.
#
#   scripts/boot-test-v4.sh [build-directory]   (default: build/v4.0)
#
# Requires: qemu-system-i386, mtools.
set -euo pipefail

if [ $# -gt 0 ]; then out=$1; else out=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)/build/v4.0; fi
limit=${BOOT_TIMEOUT:-120}
for tool in qemu-system-i386 mformat mcopy mattrib; do
    command -v "$tool" >/dev/null || { echo "$tool is not installed" >&2; exit 1; }
done

work=$(mktemp -d)
qemu=
trap '[ -z "$qemu" ] || kill "$qemu" 2>/dev/null || true; rm -rf "$work"' EXIT
img=$out/msdos400.img

# mformat keeps the MS-DOS boot code and fills in the 1.44 MB disk geometry.
rm -f "$img"
mformat -C -i "$img" -f 1440 -B "$out/msboot.bin" ::
# The boot code defaults to drive 80h; like FORMAT, set it to 0 for a floppy.
printf '\0' | dd of="$img" bs=1 seek=36 conv=notrunc status=none
# IO.SYS and MSDOS.SYS must be the first two directory entries.
for f in IO.SYS MSDOS.SYS COMMAND.COM MEM.EXE CHKDSK.COM FC.EXE ATTRIB.EXE; do
    mcopy -i "$img" "$out/bin/$f" "::$f"
done
mattrib -i "$img" +s +h +r ::IO.SYS ::MSDOS.SYS

# The test disk is a copy, so that the published image has no AUTOEXEC.BAT.
cp "$img" "$work/test.img"
# Regression tests for FC, which used to overrun its file name buffers: too many
# files, and a name longer than 80 characters.
many=$(printf ' f%.0s' {1..55})
long=$(printf 'LONGNAME\\%.0s' {1..11})END.TXT
printf '%s\r\n' '@echo off' 'ver > com1' 'mem > com1' 'chkdsk > com1' \
    'fc /b mem.exe mem.exe > com1' \
    "fc$many > com1" \
    "fc $long mem.exe > com1" \
    'echo BOOT-TEST-DONE > com1' > "$work/autoexec.bat"
mcopy -i "$work/test.img" "$work/autoexec.bat" ::AUTOEXEC.BAT

touch "$work/serial"
qemu-system-i386 -m 4 -drive "file=$work/test.img,format=raw,if=floppy" -boot a \
    -display none -monitor none -net none -serial "file:$work/serial" &
qemu=$!
for ((i = 0; i < limit; i++)); do
    if grep -aq BOOT-TEST-DONE "$work/serial" || ! kill -0 "$qemu" 2>/dev/null; then break; fi
    sleep 1
done
tr -d '\r' < "$work/serial"

for expected in 'MS-DOS Version 4.00' 'bytes total memory' 'bytes available on disk' \
                'no differences encountered' 'usage: fc' "cannot open $long - " \
                'BOOT-TEST-DONE'; do
    grep -aqF "$expected" "$work/serial" || { echo "BOOT TEST FAILED: '$expected' not seen" >&2; exit 1; }
done
echo "OK: MS-DOS 4.00 boots ($img)"
