"""Rotation and accounting for one tool's full directory backups."""
from datetime import datetime
from pathlib import Path
import re
import shutil
import stat
import uuid


KEEP = 2
# Older releases did not include microseconds. Never treat arbitrary folders
# in backups/ as managed snapshots.
_NAME = re.compile(r'([0-9]{8}-[0-9]{6})-(?:([0-9]{6})-)?[0-9a-f]{8}')


def _linked(info):
    return (stat.S_ISLNK(info.st_mode) or
            getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _size(root):
    total = 0
    for path in root.iterdir():
        info = path.lstat()
        if _linked(info):
            continue
        if stat.S_ISDIR(info.st_mode):
            total += _size(path)
        elif stat.S_ISREG(info.st_mode):
            total += info.st_size
    return total


class BackupHistory:
    def __init__(self, root: Path, journal: Path, marker: str):
        self.root, self.journal, self.marker = root, journal, marker

    def _check_root(self):
        if _linked(self.root.lstat()) or _linked(self.root.parent.lstat()):
            raise OSError('Папка резервных копий перенаправлена. Проверьте путь.')

    def destination(self):
        self._check_root()
        name = datetime.now().strftime('%Y%m%d-%H%M%S-%f-') + uuid.uuid4().hex[:8]
        return self.root / name

    def snapshots(self):
        self._check_root()
        found = []
        for path in self.root.iterdir():
            match = _NAME.fullmatch(path.name)
            if not match:
                continue
            info = path.lstat()
            if _linked(info) or not stat.S_ISDIR(info.st_mode):
                continue
            try:
                marker = (path / self.marker).lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(marker.st_mode) and not _linked(marker):
                found.append((match[1], match[2] or '000000', path))
        return tuple(path for _, _, path in sorted(found, reverse=True))

    def usage(self):
        copies = self.snapshots()
        return copies, sum(_size(path) for path in copies)

    def _remove(self, paths):
        removed = 0
        for path in paths:
            self._check_root()
            if self.journal.exists():
                raise OSError('Установка не завершена. Очистка приостановлена.')
            if _linked(path.lstat()):
                raise OSError('Путь к резервной копии изменился.')
            # Python 3.12 rmtree does not descend into directory junctions.
            shutil.rmtree(path)
            removed += 1
        return removed

    def clear(self, confirmed):
        copies = self.snapshots()
        if copies != confirmed:
            raise ValueError('Список копий изменился. Проверьте его и повторите очистку.')
        try:
            return self._remove(copies)
        except OSError as exc:
            raise OSError('Не удалось удалить все копии. Закройте открытые файлы '
                          'и повторите попытку. Текущая версия не затронута.') from exc

    def rotate(self, log):
        """Only after a successful swap and, if applicable, restart."""
        try:
            removed = self._remove(self.snapshots()[KEEP:])
        except OSError:
            log('Не удалось очистить старые копии. Установка завершена. '
                'Повторите очистку в настройках или при следующем обновлении.')
        else:
            if removed:
                log(f'Удалено старых резервных копий: {removed}. Оставлено: {KEEP}.')
