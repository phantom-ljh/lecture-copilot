"""Bound observed formal-busy admission without queuing or cancelling audio jobs."""
import time


class PreviewPriorityGate:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.busy_since = None
        self.budget = None

    def blocked(self, busy, budget):
        # Called synchronously on the API event loop. Zero retains strict priority.
        if not busy or budget == 0 or budget != self.budget:
            self.busy_since = None
        self.budget = budget
        if not busy:
            return False
        if budget == 0:
            return True
        now = self.clock()
        if self.busy_since is None:
            self.busy_since = now
        return now - self.busy_since < budget
