import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock
import zipfile

from zapretdesk.core import (
    BundleStore, Settings, Controller, Probe, Cancelled, atomic_json,
    validate_bundle, safe_extract, find_bundle, strategies, discord_probe, download,
)
from zapretdesk.windows import Engine
from zapretdesk.diagnostics import classify


def bundle(root):
    for name in ['service.bat', 'bin/winws.exe', 'bin/WinDivert.dll', 'bin/WinDivert64.sys',
                 'lists/list-general.txt', 'general.bat', 'general (ALT2).bat', 'general (ALT10).bat']:
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text('fixture', encoding='utf-8')
    return root


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = BundleStore(self.root / 'data')

    def test_backup_rotation_handles_old_names_and_only_removes_owned_copies(self):
        manual = bundle(self.store.backups / 'manual')
        foreign = self.store.backups / '20240101-120000-ffffffff'
        foreign.mkdir()
        oldest = bundle(self.store.backups / '20240101-120000-aaaaaaaa')
        old = bundle(self.store.backups / '20240202-120000-bbbbbbbb')
        fresh = bundle(self.store.backups / '20240202-120000-123456-11111111')
        self.store.history.rotate(Mock())
        self.assertFalse(oldest.exists())
        copies, size = self.store.history.usage()
        self.assertEqual(copies, (fresh, old))
        self.assertEqual(size, 2 * 8 * len(b'fixture'))
        self.assertEqual(self.store.history.clear(copies), 2)
        self.assertTrue(manual.exists() and foreign.exists())

    def test_cleanup_refuses_pending_recovery_and_stale_confirmation(self):
        copy = bundle(self.store.history.destination())
        confirmed = self.store.history.snapshots()
        atomic_json(self.store.journal, {'backup':copy.name})
        with self.assertRaises(OSError):
            self.store.history.clear(confirmed)
        self.store.journal.unlink()
        other = bundle(self.store.history.destination())
        with self.assertRaises(ValueError):
            self.store.history.clear(confirmed)
        self.assertTrue(copy.exists() and other.exists())

    def test_locked_backup_does_not_break_install(self):
        copies = [bundle(self.store.history.destination()) for _ in range(3)]
        log = Mock()
        with patch('zapretdesk.backups.shutil.rmtree', side_effect=PermissionError('locked')):
            self.store.history.rotate(log)
        log.assert_called_once()
        self.assertTrue(all(path.exists() for path in copies))

    def test_linked_backup_is_neither_counted_nor_deleted(self):
        target = bundle(self.store.current)
        copy = bundle(self.store.history.destination())
        try:
            self.store.history.destination().symlink_to(target, target_is_directory=True)
            (copy/'linked').symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest('Host does not allow symlinks')
        copies, size = self.store.history.usage()
        self.assertEqual(copies, (copy,))
        self.assertEqual(size, 8 * len(b'fixture'))
        self.store.history.clear(copies)
        validate_bundle(target)

    def test_install_and_backup_are_whole_folders(self):
        old = bundle(self.store.current)
        (old / 'my-settings.txt').write_text('old')
        new = bundle(self.root / 'new')
        (new / 'only-new.txt').write_text('new')
        backup = self.store.commit(new)
        self.assertTrue((backup / 'my-settings.txt').exists())
        self.assertFalse((self.store.current / 'my-settings.txt').exists())
        self.assertTrue((self.store.current / 'only-new.txt').exists())
        self.assertFalse(self.store.journal.exists())

    def test_bad_bundle_does_not_replace_old(self):
        bundle(self.store.current)
        new = bundle(self.root / 'new')
        (new / 'bin/winws.exe').unlink()
        with self.assertRaises(ValueError):
            self.store.commit(new)
        self.assertTrue((self.store.current / 'bin/winws.exe').exists())

    def test_rename_failure_restores_old(self):
        bundle(self.store.current)
        new = bundle(self.root / 'new')
        real_rename = Path.rename
        def fail_once(path, target):
            if path == new:
                raise PermissionError('locked')
            return real_rename(path, target)
        with patch.object(Path, 'rename', fail_once), self.assertRaises(PermissionError):
            self.store.commit(new)
        self.assertTrue((self.store.current / 'service.bat').exists())
        self.assertFalse(self.store.journal.exists())

    def test_recover_interrupted_install(self):
        old = bundle(self.store.backups / 'old')
        atomic_json(self.store.journal, {'backup': 'old'})
        self.store.recover()
        self.assertTrue(self.store.current.exists())
        self.assertFalse(old.exists())

    def test_recover_committed_install_keeps_new(self):
        bundle(self.store.current)
        bundle(self.store.backups / 'old')
        atomic_json(self.store.journal, {'backup': 'old'})
        self.store.recover()
        self.assertTrue((self.store.backups / 'old').exists())
        self.assertFalse(self.store.journal.exists())

    def test_import_copies_without_touching_source(self):
        source = bundle(self.root / 'source')
        temp, prepared = self.store.prepare_local(source, threading.Event())
        self.store.commit(prepared)
        self.assertTrue(source.exists())
        self.assertTrue(self.store.current.exists())

    def test_import_rejects_parent_and_own_folder(self):
        bundle(self.store.current)
        for path in [self.root, self.store.current]:
            with self.assertRaises(ValueError):
                self.store.prepare_local(path, threading.Event())

    def test_cancel_import_preserves_current(self):
        bundle(self.store.current)
        source = bundle(self.root / 'source')
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            self.store.prepare_local(source, cancel)
        self.assertTrue(self.store.current.exists())
        self.assertEqual(list(self.store.base.glob('stage-*')), [])

    def test_invalid_settings_fall_back_to_defaults(self):
        p = self.root / 'settings.json'
        p.write_text('broken')
        self.assertEqual(Settings.load(p), Settings())
        atomic_json(p, {'auto_connect': 'yes', 'strategy': 1, 'auto_repair': False})
        self.assertEqual(Settings.load(p), Settings(auto_repair=False))

    def test_strategy_natural_order(self):
        bundle(self.store.current)
        self.assertEqual([p.name for p in strategies(self.store.current)],
                         ['general (ALT2).bat', 'general (ALT10).bat', 'general.bat'])

    def test_release_preparation_failure_keeps_running_bundle(self):
        bundle(self.store.current)
        with patch('zapretdesk.core.download', side_effect=RuntimeError('network')):
            with self.assertRaises(RuntimeError):
                self.store.prepare_release({'tag':'1'}, {'name':'a.zip'}, threading.Event(), lambda s: None)
        self.assertTrue(self.store.current.exists())
        self.assertEqual(list(self.store.base.glob('stage-*')), [])


class ArchiveTests(unittest.TestCase):
    def test_zapret2_archive_and_missing_module(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            release = bundle(root / 'release')
            (release / 'bin/winws.exe').rename(release / 'bin/winws2.exe')
            (release / 'lua').mkdir()
            for name in ('blobs.lua', 'zapret-lib.lua', 'zapret-antidpi.lua'):
                (release / 'lua' / name).write_text('fixture')
            self.assertEqual(find_bundle(root), release)
            (release / 'lua/zapret-lib.lua').unlink()
            with self.assertRaisesRegex(ValueError, 'lua/zapret-lib.lua'):
                find_bundle(root)

    def test_missing_service_is_not_a_process_conflict(self):
        with tempfile.TemporaryDirectory() as t:
            root = bundle(Path(t))
            (root / 'service.bat').unlink()
            with self.assertRaisesRegex(ValueError, 'service.bat') as error:
                find_bundle(root)
            self.assertEqual(classify(error.exception)[0], 'files')

    def test_engine_recognizes_only_owned_zapret_processes(self):
        engine = Engine()
        with patch.object(engine, 'pids', return_value=[42]) as pids, \
                patch('zapretdesk.windows.psutil.Process') as process:
            for name in ('winws.exe', 'WINWS2.EXE', 'cmd.exe', 'other.exe'):
                process.return_value.name.return_value = name
                self.assertEqual(engine.running(), name in ('winws.exe', 'WINWS2.EXE'))
            pids.return_value = []
            process.return_value.name.return_value = 'winws2.exe'
            self.assertFalse(engine.running())

    def test_windows_unsafe_names_rejected_before_any_extraction(self):
        bad_names = ['../escape', '/absolute', 'C:/windows/x', 'a\\..\\x',
                     'file:stream', 'NUL.txt', 'x./file', 'x /file']
        for name in bad_names:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as t:
                root = Path(t)
                with zipfile.ZipFile(root / 'a.zip', 'w') as z:
                    z.writestr('safe.txt', 'hello')
                    z.writestr(name, 'bad')
                with self.assertRaises(ValueError):
                    safe_extract(root / 'a.zip', root / 'out')
                self.assertFalse((root / 'out/safe.txt').exists())

    def test_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            with zipfile.ZipFile(root / 'a.zip', 'w') as z:
                item = zipfile.ZipInfo('link')
                item.external_attr = 0o120777 << 16
                z.writestr(item, '../outside')
            with self.assertRaises(ValueError):
                safe_extract(root / 'a.zip', root / 'out')

    def test_case_collisions_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            with zipfile.ZipFile(root / 'a.zip', 'w') as z:
                z.writestr('A.txt', 'a')
                z.writestr('a.txt', 'b')
            with self.assertRaises(ValueError):
                safe_extract(root / 'a.zip', root / 'out')

    def test_nested_release_is_located(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            expected = bundle(root / 'release')
            self.assertEqual(find_bundle(root), expected)

    def test_multiple_bundles_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            bundle(root / 'a')
            bundle(root / 'b')
            with self.assertRaises(ValueError):
                find_bundle(root)


class FakeEngine:
    def __init__(self):
        self.active = True
        self.name = 'general.bat'
        self.started = []

    def running(self):
        return self.active

    def stop(self):
        self.active = False

    def start(self, root, name, cancel):
        self.name = name
        self.started.append(name)
        self.active = True


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = BundleStore(Path(self.tmp.name))
        bundle(self.store.current)
        self.engine = FakeEngine()
        self.settings = Settings(strategy='general.bat')
        self.cancel = threading.Event()
        self.good = Probe(True, True, True, 'ok')
        self.bad = Probe(False, False, False, 'fail')

    def controller(self, probe, online=lambda c: True):
        return Controller(self.engine, self.store, self.settings, lambda s: None, probe, online)

    def test_first_working_strategy_saved_after_two_checks(self):
        count = []
        def probe(c):
            count.append(self.engine.name)
            return self.good if self.engine.name == 'general (ALT2).bat' else self.bad
        self.controller(probe).search(self.cancel)
        self.assertEqual(self.settings.strategy, 'general (ALT2).bat')
        self.assertEqual(count.count('general (ALT2).bat'), 2)
        self.assertTrue(self.engine.active)

    def test_one_success_is_not_enough(self):
        results = iter([self.good, self.bad, self.bad, self.bad])
        with self.assertRaises(RuntimeError):
            self.controller(lambda c: next(results)).search(self.cancel)
        self.assertEqual(self.settings.strategy, 'general.bat')
        self.assertEqual(self.engine.name, 'general.bat')

    def test_failure_restores_previous(self):
        with self.assertRaises(RuntimeError):
            self.controller(lambda c: self.bad).search(self.cancel)
        self.assertTrue(self.engine.active)
        self.assertEqual(self.engine.started[-1], 'general.bat')

    def test_cancel_restores_previous(self):
        def probe(c):
            c.set()
            raise Cancelled()
        with self.assertRaises(Cancelled):
            self.controller(probe).search(self.cancel)
        self.assertTrue(self.engine.active)
        self.assertEqual(self.engine.name, 'general.bat')

    def test_offline_does_not_touch_running_engine(self):
        with self.assertRaises(RuntimeError):
            self.controller(lambda c: self.bad, lambda c: False).search(self.cancel)
        self.assertEqual(self.engine.started, [])
        self.assertTrue(self.engine.active)

    def test_failed_search_from_off_returns_off(self):
        self.engine.active = False
        with self.assertRaises(RuntimeError):
            self.controller(lambda c: self.bad).search(self.cancel)
        self.assertFalse(self.engine.active)


class NetworkTests(unittest.TestCase):
    def test_gateway_hello_and_valid_api_required(self):
        with patch('zapretdesk.core.session') as s, patch('zapretdesk.core.websocket.create_connection') as ws:
            response = s.return_value.__enter__.return_value.get.return_value
            response.status_code = 200
            response.json.return_value = {'url':'wss://gateway.discord.gg'}
            ws.return_value.recv.return_value = json.dumps({'op':10, 'd':{'heartbeat_interval':45000}})
            self.assertTrue(discord_probe(threading.Event()).ok)
            ws.return_value.recv.return_value = json.dumps({'op':9, 'd':{}})
            self.assertFalse(discord_probe(threading.Event()).ok)

    def test_wrong_download_origin_rejected(self):
        with self.assertRaises(ValueError):
            download({'browser_download_url':'https://example.com/evil.zip'}, Path('unused'), threading.Event(), print)

    def test_digest_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as t, patch('zapretdesk.core.session') as s:
            resp = s.return_value.__enter__.return_value.get.return_value.__enter__.return_value
            resp.iter_content.return_value = [b'bad']
            asset = {'browser_download_url': 'https://github.com/Flowseal/zapret-discord-youtube/releases/download/1/x.zip',
                     'size':3, 'digest':'sha256:' + '0'*64}
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                download(asset, Path(t) / 'a.zip', threading.Event(), lambda s: None)


if __name__ == '__main__':
    unittest.main()
