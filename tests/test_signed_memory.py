# SPDX-License-Identifier: GPL-2.0-or-later
"""Signed word displacement and signed byte load with an unsigned SP offset."""
from pathlib import Path
import tempfile
import unittest

from support import INSPECTION, ROOT, Guest, guest_state


class SignedMemoryTests(unittest.TestCase):
    def setUp(self):
        directory = ROOT / ".cache/tests"
        directory.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=directory)
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_packed_or_signed_word_displacement(self):
        for op, offset in ((0xef20, -128), (0xef3e, -8), (0xef00, 0), (0xef1f, 124)):
            with self.subTest(offset=offset):
                guest = Guest()
                guest.write(INSPECTION, 0x80000101)
                guest.write(INSPECTION + 4, 0xdeadbeef)
                guest.literal(12, INSPECTION - offset)
                guest.emit(op, 0xc03f)  # [r12 + offset] |= 0x3f
                state = guest_state(self.directory, guest)
                self.assertEqual(state["inspection"][:2], [0x8000013f, 0xdeadbeef])
                self.assertEqual(state["registers"][12], INSPECTION - offset)
                self.assertEqual(state["instructions"], guest.instructions)

    def test_stack_byte_sign_extension(self):
        guest = Guest()
        guest.write(INSPECTION + 312, 0x00ff807f)
        guest.write(INSPECTION + 4092, 0x81000000)
        guest.literal(14, INSPECTION, special=True)  # SP
        guest.emit(0xe9dd, 0x3138)  # r3 = b[sp+312] (s)
        guest.emit(0xe9dd, 0x4139)
        guest.emit(0xe9dd, 0x513a)
        guest.emit(0xe9dc, 0x6139)  # unsigned control
        guest.emit(0xe9dd, 0xffff)  # r15 = b[sp+4095] (s)
        state = guest_state(self.directory, guest)
        self.assertEqual(state["registers"][3:7], [127, 0xffffff80, 0xffffffff, 128])
        self.assertEqual(state["registers"][15], 0xffffff81)
        self.assertEqual(state["specials"][14], INSPECTION)
        self.assertEqual(state["instructions"], guest.instructions)


if __name__ == "__main__":
    unittest.main()
