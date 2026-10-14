"""Per-network hints for strategy selection; successes are always rechecked."""
from __future__ import annotations
import hashlib
import json
import socket
import threading
import time
from pathlib import Path
import psutil
from .core import atomic_json

_LOCK = threading.RLock()


def network_key():
    # Local fingerprint only: no SSID, address or interface name is persisted.
    # DHCP/interface changes intentionally create a new bucket; not a network ID guarantee.
    try:
        stats = psutil.net_if_stats()
        interfaces = psutil.net_if_addrs()
    except (OSError, psutil.Error):
        return ''  # Unknown network: do not learn or reuse another network's history.
    rows = []
    for name, addresses in interfaces.items():
        if name not in stats or not stats[name].isup:
            continue
        for address in addresses:
            if address.family == socket.AF_INET and not address.address.startswith('127.'):
                rows.append((name, address.address, address.netmask))
    return hashlib.sha256(json.dumps(sorted(rows)).encode()).hexdigest()[:24] if rows else ''


class StrategyHistory:
    def __init__(self, base: Path, fingerprint=network_key):
        self.path = base / 'strategy-history.json'
        self.fingerprint = fingerprint

    def load(self):
        try:
            raw = json.loads(self.path.read_text('utf-8'))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def ranked(self, names, fallback='', context=None):
        names = list(dict.fromkeys(names))
        key = context or self.fingerprint()
        if not key:
            return sorted(names, key=lambda n:n==fallback, reverse=True)
        with _LOCK:
            bucket = self.load().get(key, {})
            if not isinstance(bucket, dict):
                bucket = {}
            def score(name):
                record = bucket.get(name)
                if not isinstance(record, dict):
                    return (1, name == fallback, 0)
                when = record.get('success', 0)
                if type(when) not in (float, int):
                    when = 0
                return (2 if when > 0 and record.get('ok') is True else 0, when, name == fallback)
            return sorted(names, key=score, reverse=True)

    def record(self, name, ok, context=None):
        if not name or len(name) > 512:
            return
        key = context or self.fingerprint()
        if not key:
            return
        with _LOCK:
            data = self.load()
            bucket = data.get(key, {})
            if not isinstance(bucket, dict):
                bucket = {}
            old = bucket.get(name, {})
            now = time.time()
            bucket[name] = {'ok': bool(ok), 'checked': now,
                            'success': now if ok else old.get('success', 0) if isinstance(old, dict) else 0}
            # Bounded storage; ignore damaged records when trimming.
            bucket = {k:v for k,v in bucket.items() if isinstance(v, dict) and isinstance(v.get('checked'), (float,int))}
            data[key] = dict(sorted(bucket.items(), key=lambda x: x[1]['checked'], reverse=True)[:100])
            data = {k:v for k,v in data.items() if isinstance(v, dict)}
            def last(bucket):
                return max((v.get('checked', 0) for v in bucket.values() if isinstance(v,dict)
                            and isinstance(v.get('checked'), (int,float))), default=0)
            data = dict(sorted(data.items(), key=lambda x: last(x[1]), reverse=True)[:12])
            atomic_json(self.path, data)
