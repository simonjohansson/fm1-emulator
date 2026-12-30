# SPDX-License-Identifier: GPL-2.0-or-later
"""Compact native CLI, CPU and cold USB regressions; no external firmware."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from support import (INSPECTION, QEMU, ROOT, USB, Guest, environment,
                     guest_state, run_guest)

FLAGS = 0x89ABCDE5
SEEDS = [0x81230000 + index * 0x10101 for index in range(16)]


def seeded_guest():
    guest = Guest()
    guest.literal(0, FLAGS)
    guest.emit(0xE064, 0x0580)  # PSR = r0.
    for register, value in enumerate(SEEDS):
        guest.literal(register, value)
    return guest


class EmulatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not QEMU.is_file():
            raise RuntimeError("Build ./emulator with mise run build before running the tests")
        cls.cache = ROOT / ".cache" / "tests"
        cls.cache.mkdir(parents=True, exist_ok=True)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=self.cache)
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def cli(self, *arguments, **kwargs):
        return subprocess.run([str(QEMU), *arguments], cwd=ROOT,
                              env=environment(), capture_output=True,
                              text=True, timeout=30, **kwargs)

    def assert_guest(self, guest, registers, count=None):
        state = guest_state(self.directory, guest)
        self.assertEqual(state["pc"], guest.pc)
        self.assertEqual(state["instructions"], guest.instructions if count is None else count)
        self.assertEqual(state["registers"], registers)
        self.assertEqual(state["specials"][5], FLAGS)
        self.assertEqual(state["irq_entries"], 0)
        return state

    def test_cli_help(self):
        result = self.cli("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Usage:", result.stdout)
        self.assertIn("FIRMWARE", result.stdout)
        self.assertIn("--headless", result.stdout)

    def test_packed_and_masks_replicate_before_complement(self):
        for encoded, mask in ((0x0055, 0x55), (0x0155, 0x00550055),
                              (0x0255, 0x55005500), (0x0355, 0x55555555),
                              (0x0333, 0x33333333), (0x030f, 0x0f0f0f0f), (0x047f, 0xff000000)):
            with self.subTest(encoded=hex(encoded)):
                guest = seeded_guest()
                guest.literal(3, 0xffffffff)
                guest.emit(0xe17c, 0x3000 | encoded)  # r12 = r3 & ~mask
                guest.emit(0xe163, 0x3000 | encoded)  # r3 = r3 & mask
                registers = list(SEEDS)
                registers[3], registers[12] = mask, 0xffffffff ^ mask
                self.assert_guest(guest, registers)

    def test_parallel_packed_and_reads_incoming_register(self):
        guest = Guest()
        guest.write(INSPECTION, 0x11223344)
        guest.literal(1, INSPECTION)
        guest.literal(3, 0xffffffff)
        guest.emit(0xf167, 0x3355, 0x6013)  # r7 = r3 & 0x55555555 # r3 = [r1]
        state = guest_state(self.directory, guest)
        self.assertEqual(state["registers"][7], 0x55555555)
        self.assertEqual(state["registers"][3], 0x11223344)
        self.assertEqual(state["instructions"], guest.instructions)

    def test_packed_store_signed_word_displacement(self):
        for op, offset in ((0xea60, -128), (0xea7e, -8), (0xea40, 0), (0xea5f, 124)):
            with self.subTest(offset=offset):
                guest = Guest()
                guest.write(INSPECTION, 0)
                guest.write(INSPECTION + 256, 0x12345678)
                guest.literal(0, INSPECTION - offset)
                guest.emit(op, 0x03ff)
                guest.literal(1, INSPECTION + 256)
                guest.load(2, 1)
                state = guest_state(self.directory, guest)
                self.assertEqual(state["inspection"][0], 0xffffffff)
                self.assertEqual(state["registers"][2], 0x12345678)
                self.assertEqual(state["registers"][0], INSPECTION - offset)

    def test_qualified_packed_or_reads_incoming_load_destination(self):
        guest = Guest()
        guest.write(INSPECTION, 0x8000beef)
        guest.literal(4, INSPECTION)
        guest.literal(6, 8)
        guest.emit(0xf140, 0x60f0, 0x604e)  # r0=r6|0xf0 # r6=h[r4].
        state = guest_state(self.directory, guest)
        self.assertEqual(state["registers"][0], 0xf8)
        self.assertEqual(state["registers"][6], 0xbeef)
        self.assertEqual(state["instructions"], guest.instructions)

    def test_qualified_packed_or_keeps_head_over_discarded_load(self):
        # Both halves write r6; the tail's load is discarded, as in stock FM-1
        # firmware's F100 A06D / 6000 bundle.
        guest = Guest()
        guest.write(INSPECTION, 0x8000beef)
        guest.literal(4, INSPECTION)
        guest.literal(6, 8)
        guest.emit(0xf146, 0x60f0, 0x604e)  # r6=r6|0xf0 # r6=h[r4].
        state = guest_state(self.directory, guest)
        self.assertEqual(state["registers"][6], 0xf8)
        self.assertEqual(state["instructions"], guest.instructions)

    def test_cli_version(self):
        result = self.cli("--version")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"FM-1 emulator \(QEMU \d+\.\d+")

    def test_cli_missing_firmware(self):
        missing = self.directory / "missing.bin"
        result = self.cli("--headless", str(missing))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot read firmware", result.stderr)
        self.assertIn(str(missing), result.stderr)

    def test_qmp_target(self):
        commands = [{"execute": "qmp_capabilities", "id": "capabilities"},
                    {"execute": "query-target", "id": "target"},
                    {"execute": "quit", "id": "quit"}]
        result = self.cli("--qemu", "-M", "none", "-S", "-display", "none",
                          "-serial", "none", "-monitor", "none", "-nodefaults",
                          "-no-user-config", "-qmp", "stdio",
                          input="".join(json.dumps(command) + "\n" for command in commands))
        self.assertEqual(result.returncode, 0, result.stderr)
        messages = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertTrue(messages and "QMP" in messages[0])
        replies = {message["id"]: message for message in messages if "id" in message}
        for command in commands:
            self.assertIn("return", replies.get(command["id"], {}), messages)
        self.assertEqual(replies["target"]["return"]["arch"], "pi32v2")

    def test_ssync_store_load(self):
        guest = seeded_guest()
        guest.literal(1, INSPECTION)
        guest.literal(0, 0x55667788)
        guest.store(0, 1)
        guest.emit(0x0022)  # SSYNC orders the store before the load.
        guest.load(2, 1)
        registers = list(SEEDS)
        registers[:3] = [0x55667788, INSPECTION, 0x55667788]
        state = self.assert_guest(guest, registers)
        self.assertEqual(state["inspection"][0], 0x55667788)

    def test_ssync_selected_and_skipped(self):
        guest = seeded_guest()
        guest.literal(0, 0)
        guest.emit(0xEA20, 0x1001)  # IF r0 == 0, one THEN / one ELSE.
        guest.emit(0x0022)  # Selected SSYNC.
        guest.literal(3, 0xBAD)  # Skipped ELSE.
        guest.literal(0, 1)
        guest.emit(0xEA20, 0x1001)
        guest.emit(0x0022)  # Skipped SSYNC.
        guest.literal(4, 0x4444)  # Selected ELSE.
        registers = list(SEEDS)
        registers[0], registers[4] = 1, 0x4444
        self.assert_guest(guest, registers, guest.instructions - 2)

    def test_unsupported_instruction_fault(self):
        guest = Guest()
        guest.literal(0, 0x12345678)
        fault_pc = guest.pc
        guest.emit(0x0023)
        result = run_guest(self.directory, guest)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsupported instruction 0x0023", result.stderr)
        self.assertIn(f"at PC 0x{fault_pc:08x} after 1 instructions", result.stderr)

    def test_ssync_does_not_complete_cold_usb_request(self):
        guest = Guest()
        request = 0x160
        polls = 64
        guest.write(USB, 0x3d)
        guest.write(USB + 4, request)
        guest.literal(2, USB + 4)
        guest.literal(5, 0x8000)  # SIE DONE bit.
        guest.literal(6, 0)
        guest.literal(7, INSPECTION)
        guest.literal(1, -polls)
        loop = guest.pc
        guest.load(3, 2)
        guest.emit(0x1634)  # r4 = r3.
        guest.emit(0x19d4)  # r4 &= r5.
        guest.emit(0x1946)  # r6 |= r4, retaining DONE from every poll.
        guest.emit(0x0022)
        guest.add(1, 1)
        guest.branch_zero(1, loop, nonzero=True)
        guest.store(3, 7)
        guest.store(6, 7, 4)
        state = guest_state(self.directory, guest)
        self.assertEqual(state["pc"], guest.pc)
        self.assertEqual(state["instructions"], guest.instructions + 7 * (polls - 1))
        self.assertEqual(state["inspection"][:2], [request, 0])
        self.assertEqual(state["irq_entries"], 0)


if __name__ == "__main__":
    unittest.main()
