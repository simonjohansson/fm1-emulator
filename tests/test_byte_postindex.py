# SPDX-License-Identifier: GPL-2.0-or-later
"""EEDE byte accesses with register post-increment."""
from pathlib import Path
import tempfile
import unittest

from support import INSPECTION, ROOT, Guest, guest_state, run_guest


class BytePostIndexTests(unittest.TestCase):
    def setUp(self):
        directory = ROOT / ".cache/tests"
        directory.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=directory)
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_load_uses_old_base_and_incoming_stride(self):
        guest = Guest()
        guest.write(INSPECTION, 0x12fe3480)
        guest.literal(3, INSPECTION)
        guest.literal(6, 2)
        guest.emit(0xeede, 0x4630)  # r4 = b[r3++=r6] (u)
        guest.emit(0xeede, 0x6630)  # r6 = b[r3++=r6] (u)
        state = guest_state(self.directory, guest)
        self.assertEqual(state["registers"][4], 0x80)
        self.assertEqual(state["registers"][6], 0xfe)
        self.assertEqual(state["registers"][3], INSPECTION + 4)
        self.assertEqual(state["instructions"], guest.instructions)

    def test_store_writes_one_byte_before_negative_stride(self):
        guest = Guest()
        guest.write(INSPECTION, 0x44332211)
        guest.literal(0, INSPECTION + 3)
        guest.literal(1, -2)
        guest.literal(7, 0x123456a5)
        guest.emit(0xeede, 0x7101)  # b[r0++=r1] = r7
        state = guest_state(self.directory, guest)
        self.assertEqual(state["inspection"][0], 0xa5332211)
        self.assertEqual(state["registers"][:2], [INSPECTION + 1, 0xfffffffe])
        self.assertEqual(state["registers"][7], 0x123456a5)
        self.assertEqual(state["instructions"], guest.instructions)

    def test_reject_unconfirmed_kind_and_load_base_alias(self):
        for fields in (0x4632, 0x463f, 0x3630):
            with self.subTest(fields=hex(fields)):
                guest = Guest()
                guest.literal(3, INSPECTION)
                guest.emit(0xeede, fields)
                result = run_guest(self.directory, guest)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("unsupported instruction 0xeede", result.stderr)
