"""Deterministic random numbers shared bit-for-bit by the Python and C++ engines.

The generator is PCG32 (O'Neill, 64-bit state, 32-bit output).  Bounded
integers use Lemire's multiply-and-reject method.  Both are a few lines in
either language, which lets tests demand *identical* sessions from the two
engines instead of merely similar statistics.

Every session gets its own generators, derived from (master seed, session
index, stream).  Results therefore do not depend on thread count, and two
conditions run with the same master seed see the same cards whenever the
condition does not change how cards are consumed.
"""
from __future__ import annotations

MASK64 = (1 << 64) - 1
MASK32 = (1 << 32) - 1

STREAM_SHOE = 0  # the table's shoe
STREAM_CONTROL = 1  # independent fresh-deck hands (shuffled control)
STREAM_OBSERVER = 2  # which face-up cards the observer fails to read
STREAM_AUX = 3  # mid-shoe join position


def mix64(x: int) -> int:
    """SplitMix64 finaliser."""
    x = (x + 0x9E3779B97F4A7C15) & MASK64
    x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
    x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & MASK64
    return x ^ (x >> 31)


class PCG32:
    MULT = 6364136223846793005

    __slots__ = ("state", "inc")

    def __init__(self, initstate: int, initseq: int):
        self.state = 0
        self.inc = ((initseq << 1) | 1) & MASK64
        self.next32()
        self.state = (self.state + initstate) & MASK64
        self.next32()

    def next32(self) -> int:
        old = self.state
        self.state = (old * self.MULT + self.inc) & MASK64
        xorshifted = (((old >> 18) ^ old) >> 27) & MASK32
        rot = old >> 59
        return ((xorshifted >> rot) | (xorshifted << ((-rot) & 31))) & MASK32

    def below(self, n: int) -> int:
        """Uniform integer in [0, n) for 1 <= n < 2**32."""
        m = self.next32() * n
        low = m & MASK32
        if low < n:
            threshold = ((1 << 32) - n) % n
            while low < threshold:
                m = self.next32() * n
                low = m & MASK32
        return m >> 32


def session_rng(master_seed: int, session_index: int, stream: int) -> PCG32:
    key = mix64(mix64(master_seed & MASK64) ^ ((session_index * 8 + stream) & MASK64))
    return PCG32(key, mix64((key + 1) & MASK64))
