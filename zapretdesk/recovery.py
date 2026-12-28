"""Transient recovery intent. No deadlines survive application shutdown."""
from dataclasses import dataclass


@dataclass
class RecoveryState:
    wanted: bool = False
    generation: int = 0
    failures: int = 0
    spent: bool = False
    last_attempt: float = -1e20
    pause_until: float = 0
    due: float = 0
    reason: str = ''

    def manual(self, enabled):
        self.generation += 1
        self.wanted = enabled
        self.failures = 0
        self.spent = False
        self.pause_until = self.due = 0
        self.reason = ''

    def pause(self, now, minutes):
        if minutes not in (5, 15, 30):
            raise ValueError('Unsupported pause duration')
        self.manual(True)
        self.pause_until = now + minutes * 60
        self.due = self.pause_until
        self.reason = 'pause'

    def observe(self, ok, now, enabled):
        if not self.wanted or self.pause_until:
            return
        if ok:
            self.failures = 0
            self.spent = False
            if self.reason == 'repair':
                self.due = 0
                self.reason = ''
        else:
            self.failures += 1
            if enabled and self.failures >= 2 and not self.spent and not self.reason:
                self.reason = 'repair'
                self.due = max(now, self.last_attempt + 600)

    def wake(self, now, enabled):
        if self.wanted and enabled and not self.pause_until and not self.reason:
            self.reason = 'wake'
            self.due = now + 15

    def ready(self, now):
        return self.wanted and bool(self.reason) and now >= self.due
