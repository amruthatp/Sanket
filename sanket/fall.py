"""Accelerometer fall detector with a spoken / button cancel window (state machine).

Feed update(t, a_g, cancel) at ~100 Hz with a_g = |acceleration| in g.
  free-fall (<0.4 g for >= 60 ms) -> impact (>2.5 g within 1 s) -> lying still (1.5 s after a 0.5 s settle, std < 0.15 g)
  -> CANCEL_WINDOW seconds in which the wearer can say CANCEL / press OK -> otherwise 'FALL' is raised.
"""
from collections import deque

import numpy as np

IDLE, FREEFALL, IMPACT, STILL, CANCEL_WIN = "IDLE", "FREEFALL", "IMPACT", "STILL_CHECK", "CANCEL_WINDOW"


class FallDetector:
    def __init__(self, ff_g=0.4, ff_s=0.06, impact_g=2.5, impact_timeout=1.0, still_s=1.5,
                 still_std=0.15, cancel_window=10.0):
        self.p = dict(ff_g=ff_g, ff_s=ff_s, impact_g=impact_g, impact_timeout=impact_timeout,
                      still_s=still_s, still_std=still_std, cancel_window=cancel_window)
        self.state, self.t0, self.ff_start = IDLE, 0.0, None
        self.buf = deque()

    def update(self, t, a, cancel=False):
        """Returns None, 'FALL' (alert to send) or 'CANCELLED'."""
        p = self.p
        if self.state == IDLE:
            if a < p["ff_g"]:
                self.ff_start = self.ff_start if self.ff_start is not None else t
                if t - self.ff_start >= p["ff_s"]:
                    self.state, self.t0 = FREEFALL, t
            else:
                self.ff_start = None
        elif self.state == FREEFALL:
            if a > p["impact_g"]:
                self.state, self.t0, self.buf = STILL, t, deque()
            elif t - self.t0 > p["impact_timeout"]:
                self.state, self.ff_start = IDLE, None
        elif self.state == STILL:
            # ignore the first 0.5 s after the impact (bounce/settling), then require stillness
            if t - self.t0 >= 0.5:
                self.buf.append(a)
            if t - self.t0 >= 0.5 + p["still_s"]:
                if np.std(self.buf) < p["still_std"]:
                    self.state, self.t0 = CANCEL_WIN, t
                else:
                    self.state, self.ff_start = IDLE, None
        elif self.state == CANCEL_WIN:
            if cancel:
                self.state, self.ff_start = IDLE, None
                return "CANCELLED"
            if t - self.t0 >= p["cancel_window"]:
                self.state, self.ff_start = IDLE, None
                return "FALL"
        return None
