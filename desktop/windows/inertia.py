"""Add a short, decaying tail to fast physical wheel gestures."""
import ctypes
import math
from ctypes import wintypes


class MouseInput(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("mouse", MouseInput)]


def scroll_target():
    user = ctypes.windll.user32
    if any(user.GetAsyncKeyState(k) & 0x8000 for k in (1, 2, 4, 16, 17, 18, 91, 92)):
        return None
    point = wintypes.POINT()
    if not user.GetCursorPos(ctypes.byref(point)):
        return None
    user.WindowFromPoint.restype = wintypes.HWND
    user.GetForegroundWindow.restype = wintypes.HWND
    return user.GetForegroundWindow(), user.WindowFromPoint(point)


def send_wheel(dx, dy):
    packets = [Input(0, MouseInput(0, 0, amount, flag, 0, 0))
               for amount, flag in ((dx, 0x1000), (dy, 0x0800)) if amount]
    if not packets:
        return True
    batch = (Input * len(packets))(*packets)
    return ctypes.windll.user32.SendInput(len(batch), batch, ctypes.sizeof(Input)) == len(batch)


class Inertia:
    def __init__(self, target=scroll_target, send=send_wheel):
        self.target, self.send = target, send
        self.reset()

    def reset(self):
        self.stamp = self.destination = None
        self.velocity = (0, 0)
        self.remainder = [0.0, 0.0]
        self.samples = 0
        self.last = self.tick = 0

    def motion(self, stamp, dx, dy, received):
        destination = self.target()
        elapsed = 0 if self.stamp is None else (stamp - self.stamp) & 0xffffffff
        reversed_direction = dx*self.velocity[0] + dy*self.velocity[1] < 0
        if (not destination or destination != self.destination or not 1 <= elapsed <= 100
                or received - self.last > 0.12 or reversed_direction):
            self.reset()
        else:
            # A fresh movement always cancels the preceding tail. Estimate speed
            # from the keyboard clock, independent of BLE notification batching.
            weight = 1 - math.exp(-elapsed / 32) if self.samples else 1
            speed = (dx * 7500 / elapsed, dy * 7500 / elapsed)
            limit = min(1, 2800 / max(1, math.hypot(*speed)))
            self.velocity = tuple(old + weight * (new * limit - old)
                                  for old, new in zip(self.velocity, speed))
            self.samples += 1
            self.remainder = [0.0, 0.0]
        self.destination, self.stamp, self.last = destination, stamp, received
        self.tick = received + min(0.085, max(0.036, elapsed * 0.00145))

    def advance(self, now):
        age = now - self.last
        if self.stamp is None or now <= self.tick:
            return
        if (age > 0.4 or now - self.tick > 0.055 or self.samples < 2 or math.hypot(*self.velocity) < 500
                or self.destination is None or self.target() != self.destination):
            self.reset()
            return
        # Integrate exponential decay across each actual timer interval.
        start = max(self.tick, now - 0.018) - self.last
        factor = 0.095 * 0.68 * (math.exp(-start / 0.095) - math.exp(-age / 0.095))
        amount = [v*factor+r for v, r in zip(self.velocity, self.remainder)]
        delta = [int(n) for n in amount]
        self.remainder = [n-d for n, d in zip(amount, delta)]
        self.tick = now
        if not self.send(*delta):
            self.reset()
