"""The README's quick start, run by bash with the tools recorded, then replayed
on a simulated board: KIMDOS remote mode fills a blank card, kimtape's tape
goes in at $2000 and the menu lists and plays what was copied."""

import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from kimdos import bench
from kimdos.build import packaged
from kimdos.cli import build_parser as kimdos_parser
from kimdos.cli import cmd_remote
from kimdos.remote import Remote
from kimtape.cli import build_parser as kimtape_parser
from kimtape.tape import Tape
from kimulator.sim import INPUT, MONITOR
from retrochipmap import labels
from kimformer.sim import Machine
from tests.conftest import REPO

PORT = "/dev/ttyUSB0"
RELEASE = "https://github.com/anarkiwi/kimformer/releases/latest/download/"
PTP = REPO / "build" / "kimformer.ptp"
TOOLS = ("pip", "sudo", "kimdos", "kimtape")
CNTL30 = labels("kim1", "ram")["CNTL30"][0]
MENU = "1. DEMO.Z3\n2. ZORK1.Z3\nStory (Q quits): "


def quick_start():
    """The shell block under the README's Quick start heading."""
    readme = (REPO / "README.md").read_text("utf-8")
    section = readme.split("## Quick start", 1)[1]
    return re.search(r"```sh\n(.*?)```", section, re.S).group(1)


def record(block, workdir):
    """Run block in workdir with each tool a bash function that logs its argv;
    returns the calls in order."""
    calls = workdir / "calls.jsonl"
    log = "import json, sys; print(json.dumps(sys.argv[1:]))"
    stubs = "".join(
        '%s() { "$PY" -c %r %s "$@" >> "$CALLS"; }\n' % (tool, log, tool)
        for tool in TOOLS
    )
    env = {**os.environ, "PY": sys.executable, "CALLS": str(calls)}
    subprocess.run(["bash", "-euc", stubs + block], cwd=workdir, env=env, check=True)
    return [json.loads(line) for line in calls.read_text("utf-8").splitlines()]


class Board:
    """A PAL-II with an empty sd2iec, served by KIMDOS, then running what
    kimtape loads."""

    def __init__(self, capsys):
        self.capsys = capsys
        self.kim = self.link = self.machine = None
        self.cntl30 = b""

    def kimdos(self, argv):
        """A kimdos remote command against the simulated board; its output."""
        args = kimdos_parser().parse_args(argv)
        assert args.cmd == "remote" and args.port == PORT
        if args.install:
            image = packaged(args.org)
            assert "remote" in image.labels
            self.kim, self.link, _ = bench.remote_rig(image, args.baud, {})
            self.cntl30 = self.kim.read(CNTL30, 2)
        assert self.link is not None, "remote mode before --install"

        def opener(_):
            remote = Remote(self.link, progress=False)
            remote.connect()
            return remote

        cmd_remote(args, opener=opener)
        return self.capsys.readouterr().out

    def kimtape(self, argv):
        """kimtape load puts the tape in memory; term is the terminal."""
        args = kimtape_parser().parse_args(argv)
        assert args.port == PORT
        if args.command == "term":
            return
        assert args.command == "load" and args.go is None
        assert args.tapes == [RELEASE + "kimformer.ptp"]
        self.link.run(0.01)
        assert self.link.reason == MONITOR
        assert self.kim.read(CNTL30, 2) == self.cntl30
        self.machine = Machine(dict(self.kim.drive.files), image=os.devnull, timer=0x5A)
        for addr, value in Tape(PTP.name, PTP.read_bytes()).mem.items():
            self.machine.kim.write(addr, bytes([value]))


@pytest.fixture(name="ptp", scope="module")
def fixture_ptp():
    """build/kimformer.ptp."""
    if not PTP.exists():
        pytest.fail(f"{PTP} missing: run make kim")
    return PTP


def test_quick_start(
    ptp, tmp_path, demo, zork, capsys, monkeypatch
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    monkeypatch.chdir(tmp_path)
    shutil.copyfile(demo, tmp_path / "demo.z3")
    shutil.copyfile(zork, tmp_path / "zork1.z3")
    calls = record(quick_start(), tmp_path)
    assert [c[0] for c in calls[:2]] == ["pip", "sudo"]
    assert "kimdos" in calls[0] and "mkfs.vfat" in calls[1]
    board = Board(capsys)
    outputs = [getattr(board, c[0])(c[1:]) for c in calls[2:]]
    assert outputs[0].startswith("73,")
    assert outputs[1:3] == ["demo.z3: %d bytes\n" % demo.stat().st_size] + [
        "zork1.z3: %d bytes\n" % zork.stat().st_size
    ]
    assert '"DEMO.Z3"' in outputs[3] and '"ZORK1.Z3"' in outputs[3]
    files = board.kim.drive.files
    assert files == {b"DEMO.Z3": demo.read_bytes(), b"ZORK1.Z3": zork.read_bytes()}
    assert not board.kim.drive.errors
    assert [c[:2] for c in calls[-2:]] == [["kimtape", "load"], ["kimtape", "term"]]
    machine = board.machine
    binary = ptp.with_suffix(".bin").read_bytes()
    assert machine.kim.read(0x2000, len(binary)) == binary
    machine.kim.mpu.pc = 0x2000
    assert machine.run().endswith(MENU)
    assert "West of House" in machine.send("2")
    assert machine.reason == INPUT
    assert not machine.drive.errors
