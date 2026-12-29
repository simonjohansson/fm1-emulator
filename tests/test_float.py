# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-precision FPU (E53F) against results captured on a real FM-1."""
from pathlib import Path
import tempfile
import unittest

from support import ROOT, Guest, guest_state, run_guest


class FloatTests(unittest.TestCase):
    def setUp(self):
        directory = ROOT / ".cache/tests"
        directory.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=directory)
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def run_op(self, operand, a, b=0, d=0, psr=0):
        """Execute E53F operand with r1 = a, r2 = b, r3 = d; return r3 and PSR."""
        guest = Guest()
        guest.literal(1, a)
        guest.literal(2, b)
        guest.literal(3, d)
        guest.literal(7, psr)
        guest.emit(0xe064, 0x7580)          # psr = r7
        guest.emit(0xe53f, operand)
        state = guest_state(self.directory, guest)
        return state["registers"][3], state["specials"][5]

    def test_arithmetic_rounds_to_nearest_even(self):
        cases = [
            (0x3210, 0x3fc00000, 0x40100000, 0x40700000),  # 1.5 + 2.25
            (0x3211, 0x3f800001, 0x3f7ffffe, 0x34800000),  # exact difference
            (0x3212, 0x3f800001, 0x3f7ffffe, 0x3f800000),  # product rounds to 1
            (0x3213, 0x3fc00000, 0x40100000, 0x3f2aaaab),  # 1.5 / 2.25
            (0x3211, 0x80000000, 0x00000000, 0x80000000),  # -0 - 0
            (0x3212, 0x00000000, 0x80000000, 0x80000000),  # 0 * -0
            (0x3212, 0x00800000, 0x3f000000, 0x00400000),  # subnormal result
            (0x3211, 0x00800001, 0x00800000, 0x00000001),
            (0x3212, 0x00400000, 0x40000000, 0x00800000),  # subnormal operand
            (0x3211, 0x00000000, 0x00000001, 0x80000001),
        ]
        for operand, a, b, expected in cases:
            with self.subTest(operand=hex(operand), a=hex(a), b=hex(b)):
                self.assertEqual(self.run_op(operand, a, b)[0], expected)

    def test_multiply_accumulate_rounds_the_product_first(self):
        # -1 + 1.0000001 * 0.99999988: a fused result would be nonzero.
        self.assertEqual(self.run_op(0x3217, 0x3f800001, 0x3f7ffffe, 0xbf800000)[0], 0)
        self.assertEqual(self.run_op(0x3218, 0x3fc00000, 0x40100000, 0x3f800000)[0], 0xc0180000)

    def test_min_max_set_compare_flags_and_order_signed_zeros(self):
        cases = [
            (0x3215, 0x3fc00000, 0x40100000, 0x3fc00000, 8),
            (0x3216, 0x3f800001, 0x3f7ffffe, 0x3f800001, 2),
            (0x3215, 0x00000000, 0x80000000, 0x80000000, 6),
            (0x3216, 0x80000000, 0x00000000, 0x00000000, 6),
        ]
        for operand, a, b, expected, flags in cases:
            with self.subTest(operand=hex(operand), a=hex(a), b=hex(b)):
                result, psr = self.run_op(operand, a, b, psr=0xf0)
                self.assertEqual(result, expected)
                self.assertEqual(psr, 0xf0 | flags)

    def test_conversions(self):
        cases = [
            (0x328f, 0x01000001, 0x4b800000),  # itof rounds to nearest even
            (0x328f, 0x80000000, 0xcf000000),
            (0x329f, 0xffffffff, 0x4f800000),  # unsigned itof
            (0x321f, 0x40f00000, 7),           # 7.5 truncates
            (0x321f, 0xbfc00000, 0xffffffff),  # -1.5 truncates toward zero
            (0x321f, 0xcf000000, 0x80000000),
        ]
        for operand, source, expected in cases:
            with self.subTest(operand=hex(operand), source=hex(source)):
                self.assertEqual(self.run_op(operand, 0, source)[0], expected)

    def test_iff_branches_compare_as_floats(self):
        # EE02 "iff (r1 > r2) goto" and EE82 "iff (r1 u<= r2) goto", captured
        # on an FM-1: equal signed zeros compare equal.
        cases = [
            (0xee02, 0x3f800000, 0x3e449ba6, True), (0xee02, 0xbfc00000, 0xbf800000, False),
            (0xee02, 0x00000000, 0x80000000, False), (0xee82, 0x00000000, 0x80000000, True),
            (0xee82, 0xbfc00000, 0x3fc00000, True), (0xee82, 0x3f800000, 0x3e449ba6, False),
        ]
        for op, a, b, taken in cases:
            with self.subTest(op=hex(op), a=hex(a), b=hex(b)):
                guest = Guest()
                guest.literal(1, a)
                guest.literal(2, b)
                guest.literal(3, 0)
                guest.emit(op, 0x1803)          # skip the next literal
                guest.literal(3, 1)
                state = guest_state(self.directory, guest)
                self.assertEqual(state["registers"][3], 0 if taken else 1)

    def test_long_iff_relations_and_signed_zero(self):
        # Bit 7 of the second word selects floating comparison. Negative
        # floats have the opposite order from their integer bit patterns.
        for op, outcomes in ((0xff42, (False, True, True)), (0xff43, (True, False, False)),
                             (0xff48, (False, False, True)), (0xff49, (True, True, False)),
                             (0xff4a, (False, True, True)), (0xff4b, (True, False, False)),
                             (0xff4c, (False, False, True)), (0xff4d, (True, True, False))):
            operands = ((0xc0000000, 0xbf800000), (0x80000000, 0), (0xbf800000, 0xc0000000))
            for (left, right), taken in zip(operands, outcomes):
                with self.subTest(op=hex(op), left=hex(left), right=hex(right)):
                    guest = Guest()
                    guest.literal(12, left)
                    guest.literal(13, right)
                    guest.literal(3, 0)
                    guest.emit(op, 0xcd80, 3)  # skip one six-byte literal when taken
                    guest.literal(3, 1)
                    state = guest_state(self.directory, guest)
                    self.assertEqual(state["registers"][3], 0 if taken else 1)
                    self.assertEqual(state["instructions"], guest.instructions - int(taken))

    def test_long_iff_negative_displacement(self):
        guest = Guest()
        guest.literal(1, 0)
        guest.literal(2, 0x3f800000)  # 1.0
        guest.literal(3, 0x40000000)  # 2.0
        guest.emit(0xe53f, 0x1210)    # r1 = r1 + r2 (f)
        guest.emit(0xff43, 0x1380, 0xfffb)  # iff (r1 < r3) goto -10
        state = guest_state(self.directory, guest)
        self.assertEqual(state["registers"][1], 0x40000000)
        self.assertEqual(state["instructions"], 7)

    def test_long_iff_rejects_reserved_bits_and_nonfinite_operands(self):
        for fields, message in ((0x1281, "unsupported instruction"), (0x1280, "unmeasured")):
            with self.subTest(fields=hex(fields)):
                guest = Guest()
                guest.literal(1, 0x7f800000)
                guest.literal(2, 0)
                guest.emit(0xff4c, fields, 0)
                result = run_guest(self.directory, guest)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)

    def test_iff_blocks_compare_as_floats(self):
        # EE11 0080 "iff (r1 > r0) {", captured on an FM-1 (bit 7 of the
        # second word selects the float compare of the register IF block).
        cases = [(0x40000000, 0x3f800000, True), (0x3f800000, 0x40000000, False),
                 (0xbf800000, 0xc0000000, True), (0x80000000, 0x00000000, False),
                 (0x00000000, 0x80000000, False)]
        for a, b, taken in cases:
            with self.subTest(a=hex(a), b=hex(b)):
                guest = Guest()
                guest.literal(1, a)
                guest.literal(0, b)
                guest.literal(3, 0)
                guest.emit(0xee11, 0x0080)      # one-instruction THEN arm
                guest.literal(3, 1)
                state = guest_state(self.directory, guest)
                self.assertEqual(state["registers"][3], 1 if taken else 0)

    def test_unmeasured_values_fault(self):
        for operand, a, b in ((0x3213, 0x3f800000, 0), (0x3210, 0x7f800000, 0),
                              (0x321f, 0, 0x4f000000)):
            with self.subTest(operand=hex(operand), a=hex(a), b=hex(b)):
                guest = Guest()
                guest.literal(1, a)
                guest.literal(2, b)
                guest.emit(0xe53f, operand)
                result = run_guest(self.directory, guest)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("unmeasured", result.stderr)


if __name__ == "__main__":
    unittest.main()
