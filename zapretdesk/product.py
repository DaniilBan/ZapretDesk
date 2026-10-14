"""Independent product preferences; existing tool settings stay compatible."""
from __future__ import annotations
import json
from pathlib import Path
from .core import atomic_json


class ProductSettings:
    def __init__(self, base: Path):
        self.path = base / 'desk.json'
        self.data = {'onboarding_completed': False, 'modules': ['zapret', 'telegram'],
                     'check_app_updates': True}
        try:
            raw = json.loads(self.path.read_text('utf-8'))
            for key in ('onboarding_completed', 'check_app_updates'):
                if type(raw.get(key)) is bool:
                    self.data[key] = raw[key]
            if isinstance(raw.get('modules'), list):
                self.data['modules'] = [x for x in raw['modules'] if x in ('zapret', 'telegram')]
        except (OSError, ValueError, AttributeError):
            pass

    def set(self, key, value):
        self.data[key] = value
        atomic_json(self.path, self.data)
