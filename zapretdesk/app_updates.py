"""Explicit, verified installer updates from a publisher-configured GitHub repository."""
from __future__ import annotations
import hashlib
import json
import os
import re
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.parse import urlparse
from . import __version__
from .core import atomic_json, checkpoint, session, download

ROOT = Path(__file__).resolve().parent.parent


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(r'v?\d+\.\d+\.\d+', value):
        raise ValueError('Ожидалась стабильная версия вида 1.6.0.')
    return tuple(int(x) for x in value.removeprefix('v').split('.'))


def repository(config_path=None):
    try:
        cfg = json.loads((config_path or ROOT/'release-channel.json').read_text('utf-8'))
        repo = cfg.get('repository', '')
        if not repo:
            return ''
        if (not isinstance(repo,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+', repo)
                or repo.split('/')[1] in ('.', '..')):
            raise ValueError('Некорректный репозиторий обновлений.')
        if cfg.get('channel') != 'stable':
            raise ValueError('Поддерживается только стабильный канал обновлений.')
        return repo
    except FileNotFoundError:
        return ''


def release_from_json(data, repo):
    if not isinstance(data, dict) or data.get('draft') or data.get('prerelease'):
        raise ValueError('Релиз не является опубликованной стабильной версией.')
    tag = data.get('tag_name', '')
    version_tuple(tag)
    version = tag.removeprefix('v')
    name = f'ZapretDesk-Setup-{version}-x64.exe'
    assets = [a for a in data.get('assets', []) if isinstance(a, dict)
              and a.get('name') == name and a.get('state') == 'uploaded']
    if len(assets) != 1:
        raise ValueError('В релизе нет единственного установщика Windows x64: ' + name)
    asset = assets[0]
    digest = asset.get('digest', '')
    if not isinstance(digest, str) or not re.fullmatch(r'sha256:[0-9a-fA-F]{64}', digest):
        raise ValueError('GitHub не предоставил SHA-256 установщика. Автоустановка заблокирована.')
    expected_url = f'https://github.com/{repo}/releases/download/{tag}/{name}'
    if asset.get('browser_download_url') != expected_url:
        raise ValueError('Установщик находится за пределами настроенного релиза.')
    if type(asset.get('size')) is not int or not 0 < asset['size'] <= 256 * 1024 * 1024:
        raise ValueError('Недопустимый размер установщика.')
    return {'version': version, 'tag': tag, 'repo': repo, 'asset': asset,
            'notes': str(data.get('body') or 'Описание изменений отсутствует.')[:30000],
            'url': f'https://github.com/{repo}/releases/tag/{tag}'}


class AppUpdater:
    def __init__(self, base: Path, repo=None):
        self.base = base
        self.repo = repository() if repo is None else repo
        self.cache = base / 'app-updates'

    def release(self, cancel, tag=None):
        if not self.repo:
            raise RuntimeError('Издатель ещё не настроил репозиторий обновлений Zapret Desk.')
        checkpoint(cancel)
        endpoint = 'latest' if tag is None else 'tags/v' + '.'.join(map(str, version_tuple(tag)))
        with session() as s:
            response = s.get(f'https://api.github.com/repos/{self.repo}/releases/{endpoint}', timeout=(8,20))
            if response.status_code in (403, 429):
                raise RuntimeError('GitHub ограничил запросы. Повторите позже.')
            response.raise_for_status()
            data = response.json()
        checkpoint(cancel)
        result = release_from_json(data, self.repo)
        if tag and version_tuple(result['version']) != version_tuple(tag):
            raise ValueError('GitHub вернул другую версию установщика.')
        return result

    def verify_cached(self, record):
        # Cache paths are derived, never trusted from saved JSON.
        if record.get('repo') != self.repo:
            raise ValueError('Установщик относится к другому репозиторию.')
        version_tuple(record.get('version'))
        name = f'ZapretDesk-Setup-{record["version"]}-x64.exe'
        path = self.cache / name
        expected = record.get('sha256', '')
        if not re.fullmatch('[0-9a-f]{64}', expected):
            raise ValueError('Нет контрольной суммы сохранённого установщика.')
        h = hashlib.sha256()
        with path.open('rb') as f:
            for chunk in iter(lambda: f.read(1024*1024), b''):
                h.update(chunk)
        if h.hexdigest() != expected:
            raise ValueError('Сохранённый установщик повреждён. Скачайте его заново.')
        return path

    def cached(self):
        result = []
        for path in self.cache.glob('*.json'):
            try:
                record = json.loads(path.read_text('utf-8'))
                self.verify_cached(record)
                result.append(record)
            except (OSError, ValueError, TypeError, AttributeError):
                continue
        return sorted(result, key=lambda r: version_tuple(r['version']), reverse=True)

    def fetch(self, release, cancel, log, progress=None):
        # Validate again at the download boundary, including when passed by UI.
        release = release_from_json({'tag_name':release['tag'], 'assets':[release['asset']],
                                     'body':release['notes']}, self.repo)
        self.cache.mkdir(parents=True, exist_ok=True)
        record = {'version':release['version'], 'repo':self.repo,
                  'sha256':release['asset']['digest'].split(':')[1].lower()}
        try:
            self.verify_cached(record)
            return record
        except (OSError, ValueError):
            pass
        with tempfile.TemporaryDirectory(dir=self.cache, prefix='download-') as temp:
            target = Path(temp)/'setup.exe'
            log('Скачиваем Zapret Desk ' + release['version'] + '…')
            download(release['asset'], target, cancel, log, repo=self.repo, progress=progress)
            checkpoint(cancel)
            # Digest checked by download(); own verification guards future changes.
            with target.open('rb') as stream:
                actual = hashlib.file_digest(stream, 'sha256').hexdigest()
                stream.seek(0)
                header = stream.read(2)
            if actual != record['sha256']:
                raise ValueError('Контрольная сумма установщика не совпала.')
            if header != b'MZ':
                raise ValueError('Файл не является Windows EXE.')
            final = self.cache / release['asset']['name']
            os.replace(target, final)
            atomic_json(final.with_suffix('.json'), record)
        return record

    def prepare(self, release, cancel, log, progress=None):
        # A local cache manifest is not a trusted source for the rollback digest.
        log('Проверяем предыдущую версию для возврата…')
        previous = self.release(cancel, __version__)
        if version_tuple(release['version']) <= version_tuple(__version__):
            raise ValueError('Нужна более новая версия Zapret Desk.')
        total = previous['asset']['size'] + release['asset']['size']
        offset = 0
        def report(done, size):
            if progress:
                progress(min(100, (offset + done) * 100 // total))
        current = self.fetch(previous, cancel, log, report)
        checkpoint(cancel)
        offset = previous['asset']['size']
        report(0, total)
        new = self.fetch(release, cancel, log, report)
        checkpoint(cancel)
        report(release['asset']['size'], total)
        return {'new':new, 'previous':current}

    def backup_settings(self):
        self.cache.mkdir(parents=True, exist_ok=True)
        # No Telegram secret/config.json is put in this backup.
        with tempfile.NamedTemporaryFile(prefix='settings-', suffix='.zip', dir=self.cache, delete=False) as f:
            target = Path(f.name)
        with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as z:
            for name in ('settings.json','desk.json','telegram/settings.json',
                         'strategy-history.json','telegram/strategy-history.json'):
                p = self.base/name
                if p.is_file(): z.write(p, name)
        return target
