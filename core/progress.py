"""Remaining time of a long computation. Pure Python.

`EtaEstimator.update(fraction, now)` is fed with the progress (0..1) of a background task and returns the estimated
seconds that are left. It blends the average speed since the start with the speed of the last seconds (a task that gets
slower, for example kriging with more neighbours at the end, is followed), smooths the result so that the display does
not jump, and says nothing (None) until there is enough information."""
from collections import deque

MAX_ETA = 48 * 3600.0              # longer estimates are not shown as a number


class EtaEstimator:
    def __init__(self, min_fraction=0.03, min_seconds=3.0, recent_seconds=20.0, smoothing=0.5):
        if not (0.0 <= min_fraction < 1.0 and min_seconds >= 0 and recent_seconds > 0 and 0.0 < smoothing <= 1.0):
            raise ValueError("Invalid ETA estimator settings.")
        self.min_fraction, self.min_seconds = min_fraction, min_seconds
        self.recent_seconds, self.smoothing = recent_seconds, smoothing
        self.reset()

    def reset(self):
        self._start = None                 # (time, fraction) of the first sample
        self._samples = deque()            # recent (time, fraction)
        self._last_fraction = 0.0
        self._eta = None

    def update(self, fraction, now):
        """Seconds left (float) or None while it cannot be said yet."""
        if fraction != fraction:                           # NaN
            return self._eta
        fraction = min(1.0, max(0.0, float(fraction)))
        if self._start is None or fraction < self._last_fraction - 0.05:
            self.reset()                                   # a new stage that starts again from 0: start over
            self._start = (now, fraction)
        self._last_fraction = max(self._last_fraction, fraction) if self._samples else fraction
        self._samples.append((now, fraction))
        while len(self._samples) > 2 and now - self._samples[0][0] > self.recent_seconds:
            self._samples.popleft()
        t0, f0 = self._start
        elapsed, done = now - t0, fraction - f0
        if fraction >= 1.0:
            self._eta = 0.0
            return 0.0
        if elapsed < self.min_seconds or fraction < self.min_fraction or done <= 0:
            return None
        rate = done / elapsed
        ts, fs = self._samples[0]
        if now - ts >= 2.0 and fraction > fs:
            rate = 0.5 * rate + 0.5 * ((fraction - fs) / (now - ts))
        if rate <= 0:
            return self._eta
        eta = (1.0 - fraction) / rate
        self._eta = eta if self._eta is None else (1 - self.smoothing) * self._eta + self.smoothing * eta
        return self._eta if self._eta <= MAX_ETA else None


def format_duration(seconds):
    """'12 s', '2 min 10 s', '1 h 05 min'; '< 5 s' for the last moments and '> 2 days' for absurd values."""
    if seconds is None or seconds != seconds:
        return ""
    if seconds < 5:
        return "< 5 s"
    if seconds >= 2 * 86400:
        return "> 2 days"
    s = int(round(seconds))
    if s < 60:
        return "%d s" % s
    m, s = divmod(s, 60)
    if m < 60:
        return "%d min %02d s" % (m, s)
    h, m = divmod(m, 60)
    return "%d h %02d min" % (h, m)
