"""Anti-replay: sliding-window bitmap (RFC 4303 §3.4.3 style) + timestamp freshness window."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ReplayWindow:
    size: int = 64
    highest: int = 0
    bitmap: int = 0
    freshness_s: float = 30.0

    def check_and_update(self, seq: int, ts: float | None = None, now: float | None = None) -> tuple[bool, str]:
        if ts is not None and now is not None and abs(now - ts) > self.freshness_s:
            return False, f"stale: timestamp outside ±{self.freshness_s:g}s freshness window"
        if seq <= 0:
            return False, "invalid sequence number"
        if seq > self.highest:
            shift = seq - self.highest
            self.bitmap = ((self.bitmap << shift) | 1) & ((1 << self.size) - 1) if shift < self.size else 1
            self.highest = seq
            return True, "accepted (new highest)"
        offset = self.highest - seq
        if offset >= self.size:
            return False, "rejected: too old (left of window)"
        if self.bitmap & (1 << offset):
            return False, "rejected: duplicate (replay)"
        self.bitmap |= 1 << offset
        return True, "accepted (in-window, first time)"
