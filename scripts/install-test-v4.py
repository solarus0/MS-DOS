#!/usr/bin/env python3
"""Install MS-DOS 4.0 on a blank hard disk with SELECT, then boot from it.

    scripts/install-test-v4.py [build-directory]    (default: build/v4.0)

Run build-v4.sh and boot-test-v4.sh first: this test starts from their files.
SELECT is driven like a user would, through QEMU: the test reads the text
screen, sends keys and swaps diskettes.
Requires: qemu-system-i386, mtools.
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIMEOUT = float(os.environ.get("INSTALL_TIMEOUT", "60"))    # for each screen
DISK_SIZE = 20808704                                        # 20 MB, 63 sectors/track
PARTITION = 63 * 512
KEYS = {" ": "spc", ":": "shift-semicolon", ".": "dot"}


class Failure(Exception):
    pass


class Machine:
    def __init__(self, work, boot, disk, floppy=None):
        self.memory = work / "screen.bin"
        path = work / "monitor.sock"
        path.unlink(missing_ok=True)
        command = ["qemu-system-i386", "-m", "4", "-display", "none", "-net", "none",
                   "-monitor", f"unix:{path},server,nowait", "-boot", boot,
                   "-drive", f"file={disk},format=raw,if=ide"]
        if floppy:
            command += ["-drive", f"file={floppy},format=raw,if=floppy"]
        self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL)
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.settimeout(30)
        deadline = time.monotonic() + 15
        while True:
            try:
                self.socket.connect(str(path))
                break
            except OSError:
                if self.process.poll() is not None or time.monotonic() > deadline:
                    self.close()
                    raise Failure("QEMU did not start")
                time.sleep(0.1)
        self._reply()

    def _reply(self):
        data = b""
        while not data.endswith(b"(qemu) "):
            chunk = self.socket.recv(65536)
            if not chunk:
                raise Failure("QEMU stopped")
            data += chunk

    def command(self, text):
        self.socket.sendall(text.encode() + b"\n")
        self._reply()

    def close(self):
        self.process.kill()
        self.process.wait()
        self.socket.close()

    def screen(self):
        """The 80x25 text screen, decoded from code page 437."""
        self.command(f'pmemsave 0xb8000 4000 "{self.memory}"')
        text = self.memory.read_bytes()[::2].replace(b"\0", b" ").decode("cp437")
        return "\n".join(text[i:i + 80].rstrip() for i in range(0, 2000, 80))

    def wait(self, *expected):
        """Wait until one of the texts is on a screen that stopped changing."""
        deadline = time.monotonic() + TIMEOUT
        previous, since = None, time.monotonic()
        while time.monotonic() < deadline:
            screen = self.screen()
            if screen != previous:
                previous, since = screen, time.monotonic()
            elif time.monotonic() - since >= 1:
                for text in expected:
                    if text in screen:
                        print("  screen:", text, flush=True)
                        return text
            time.sleep(0.2)
        raise Failure(f"expected {' or '.join(map(repr, expected))}, the screen shows:\n{previous}")

    def key(self, name):
        self.command("sendkey " + name)
        time.sleep(0.2)

    def type(self, line):
        for char in line:
            self.key(KEYS.get(char, char))
        self.key("ret")

    def insert(self, image):
        self.command(f'change floppy0 "{image}" raw')


def run(*command, **options):
    return subprocess.run([str(c) for c in command], check=True, **options)


def make_install_disk(build, work):
    """One 1.44 MB diskette holding every file, so SELECT finds them all on it."""
    image = work / "install.img"
    shutil.copy(build / "msdos400.img", image)
    listing = run("mdir", "-b", "-a", "-i", image, "::", capture_output=True, text=True).stdout
    present = {line.strip()[3:].upper() for line in listing.splitlines()}
    run("mcopy", "-i", image, *[f for f in sorted((build / "bin").iterdir()) if f.name not in present], "::")
    (work / "auto").write_bytes(b"@ECHO OFF\r\nSELECT MENU\r\n")
    (work / "config").write_bytes(b"FILES=20\r\nBUFFERS=20\r\nDEVICE=ANSI.SYS\r\n"
                                  b"DEVICE=DISPLAY.SYS CON=(EGA,437,2)\r\n")
    run("mcopy", "-i", image, work / "auto", "::AUTOEXEC.BAT")
    run("mcopy", "-i", image, work / "config", "::CONFIG.SYS")
    return image


def check_help_frame(screen):
    """The help window comes from the CP437 characters restored in USA.INF."""
    lines = screen.split("\n")
    top = next((i for i, l in enumerate(lines) if "┌" + "─" * 54 + "┐" in l), None)
    if top is None:
        raise Failure("no top border in the help window:\n" + screen)
    left = lines[top].index("┌")
    frame = [l[left:left + 56] for l in lines[top + 1:top + 13]]
    ok = (len(frame) == 12
          and all(len(l) == 56 and l[0] == l[-1] == "│" for l in frame[:9] + frame[10:11])
          and frame[9] == "├" + "─" * 54 + "┤"
          and frame[11] == "└" + "─" * 54 + "┘")
    if not ok:
        raise Failure("damaged border in the help window:\n" + screen)


def install(machine, install_disk, copy_disk):
    for title in ("Insert SELECT diskette", "Welcome to DOS 4.0", "Introduction",
                  "Specify Function and Workspace"):
        machine.wait(title)
        machine.key("ret")
    machine.wait("Select Country and Keyboard")
    machine.key("f1")
    machine.wait("Accept Country and Keyboard Help")
    check_help_frame(machine.screen())
    machine.key("esc")
    # The Shell itself is not part of the published sources, hence "2".
    for title, key in (("Predefined keyboard", "ret"), ("Select Installation Drive", "ret"),
                       ("Specify DOS Location", "ret"), ("Number of Printers", "ret"),
                       ("MS-DOS Shell Option", "2"), ("Installation Options", "1"),
                       ("make a copy of", "ret")):
        machine.wait(title)
        machine.key(key)

    prompts = {"Insert the SELECT COPY": copy_disk, "Insert the INSTALL": install_disk}
    expected = list(prompts)
    for _ in range(20):
        found = machine.wait(*expected, "Partition Fixed Disk")
        if found not in prompts:
            break
        machine.insert(prompts[found])
        machine.key("ret")
        expected = [p for p in prompts if p != found]       # the prompts alternate
    else:
        raise Failure("SELECT never finished copying its diskette")
    machine.key("1")

    machine.wait("You must restart your computer")
    machine.command("system_reset")
    machine.wait("Insert SELECT diskette")
    machine.key("ret")
    machine.wait("Insert OPERATING diskette")
    machine.key("ret")
    machine.wait("Installation Complete")


def check_disk(build, work, disk):
    """Everything SELECT put in C:\\DOS must be identical to the build."""
    target = work / "installed"
    target.mkdir()
    run("mcopy", "-n", "-i", f"{disk}@@{PARTITION}", "::DOS/*.*", target,
        env={**os.environ, "MTOOLS_SKIP_CHECK": "1"})
    installed = {f.name.upper(): f for f in target.iterdir()}
    for name in ("COMMAND.COM", "FORMAT.COM", "ANSI.SYS", "FASTOPEN.EXE", "CHKDSK.COM", "XCOPY.EXE"):
        if name not in installed:
            raise Failure(f"{name} was not installed")
    built = [f for f in (build / "bin").iterdir() if f.name in installed]
    for file in built:
        if file.read_bytes() != installed[file.name].read_bytes():
            raise Failure(f"{file.name} was damaged by the installation")
    print(f"  {len(built)} installed files match the build")


def main():
    build = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/v4.0").resolve()
    for tool in ("qemu-system-i386", "mcopy", "mdir", "mformat"):
        if not shutil.which(tool):
            raise Failure(f"{tool} is not installed")
    if not (build / "msdos400.img").exists():
        raise Failure(f"{build}/msdos400.img is missing, run boot-test-v4.sh first")

    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        install_disk = make_install_disk(build, work)
        copy_disk, disk = work / "copy.img", work / "disk.img"
        run("mformat", "-C", "-i", copy_disk, "-f", "1440", "::")
        with open(disk, "wb") as file:
            file.truncate(DISK_SIZE)

        print("Installing with SELECT", flush=True)
        machine = Machine(work, "a", disk, install_disk)
        try:
            install(machine, install_disk, copy_disk)
        finally:
            machine.close()
        check_disk(build, work, disk)

        print("Booting from the hard disk", flush=True)
        machine = Machine(work, "c", disk)
        try:
            machine.wait("MS-DOS Version 4.00")
            machine.wait("C:\\>")
            machine.type("chkdsk c:")
            machine.wait("bytes available on disk")
        finally:
            machine.close()
    print("OK: SELECT installed MS-DOS 4.00 on a hard disk, and it boots")


if __name__ == "__main__":
    try:
        main()
    except (Failure, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"INSTALL TEST FAILED: {error}")
