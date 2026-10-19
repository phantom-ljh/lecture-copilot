"""One heavy ASR job at a time; formal waiters take priority over new previews."""
import threading
from contextlib import contextmanager


class ASRLaneBusy(Exception):
    pass


class _Lease:
    def __init__(self, lane):
        self.lane = lane
        self.released = False

    def release(self):
        with self.lane.condition:
            if not self.released:
                self.released = True
                self.lane.active = False
                self.lane.condition.notify_all()


class ASRLane:
    def __init__(self):
        self.condition = threading.Condition()
        self.active = False
        self.waiting = 0

    def preview(self):
        with self.condition:
            if self.active or self.waiting:
                raise ASRLaneBusy()
            self.active = True
            return _Lease(self)

    @contextmanager
    def formal(self):
        with self.condition:
            self.waiting += 1
            self.condition.notify_all()
            try:
                if not self.condition.wait_for(lambda: not self.active, timeout=30):
                    raise TimeoutError('ASR lane admission exceeded budget')
                self.active = True
                lease = _Lease(self)
            finally:
                self.waiting -= 1
                self.condition.notify_all()
        try:
            yield
        finally:
            lease.release()
