import hashlib
import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from zapretdesk import __version__
from zapretdesk.app_updates import AppUpdater, release_from_json, repository
from zapretdesk.core import Cancelled
from zapretdesk.diagnostics import redact, report_text, save_report, classify
from zapretdesk.history import StrategyHistory
from zapretdesk.product import ProductSettings


def release(version='1.7.0', body=b'MZfixture'):
    name = f'ZapretDesk-Setup-{version}-x64.exe'
    return {'tag_name': 'v'+version, 'assets': [{'name': name, 'state': 'uploaded',
        'size': len(body), 'digest': 'sha256:'+hashlib.sha256(body).hexdigest(),
        'browser_download_url': f'https://github.com/owner/desk/releases/download/v{version}/{name}'}]}


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.updater = AppUpdater(self.base, 'owner/desk')
        self.cancel = threading.Event()

    def test_asset_without_digest_or_external_url_is_rejected(self):
        for key, value in [('digest', None), ('browser_download_url', 'https://other.example/setup.exe'), ('size', True)]:
            item = release(); item['assets'][0][key] = value
            with self.assertRaises(ValueError): release_from_json(item, 'owner/desk')

    def test_prerelease_draft_or_ambiguous_asset_rejected(self):
        for key in ('draft', 'prerelease'):
            item = release();item[key] = True
            with self.assertRaises(ValueError): release_from_json(item, 'owner/desk')
        item = release();item['assets'] *= 2
        with self.assertRaises(ValueError): release_from_json(item, 'owner/desk')

    def test_fetch_and_tamper_detection(self):
        def download(asset, path, *args, **kwargs): path.write_bytes(b'MZfixture')
        with patch('zapretdesk.app_updates.download', side_effect=download):
            record = self.updater.fetch(release_from_json(release(), 'owner/desk'), self.cancel, lambda _: None)
        path = self.updater.verify_cached(record)
        self.assertEqual(len(self.updater.cached()), 1)
        path.write_bytes(b'MZchanged')
        with self.assertRaises(ValueError): self.updater.verify_cached(record)
        self.assertEqual(self.updater.cached(), [])

    def test_bad_download_and_cancel_never_commit(self):
        def download(asset, path, *args, **kwargs): path.write_bytes(b'bad')
        item = release_from_json(release(), 'owner/desk')
        with patch('zapretdesk.app_updates.download', side_effect=download):
            with self.assertRaises(ValueError): self.updater.fetch(item, self.cancel, lambda _: None)
            self.cancel.set()
            with self.assertRaises(Cancelled): self.updater.fetch(item, self.cancel, lambda _: None)
        self.assertEqual(list(self.updater.cache.glob('*.exe')), [])

    def test_prepare_requires_rollback_before_new_download(self):
        calls=[]
        current=release_from_json(release(__version__), 'owner/desk')
        new=release_from_json(release(), 'owner/desk')
        with patch.object(self.updater, 'release', return_value=current), patch.object(self.updater, 'fetch', side_effect=lambda r,*a: calls.append(r['version']) or {'version':r['version']}):
            result=self.updater.prepare(new, self.cancel, lambda _: None)
        self.assertEqual(calls,[__version__, '1.7.0'])
        self.assertEqual(result['previous']['version'],__version__)

    def test_missing_current_release_blocks_update(self):
        with patch.object(self.updater, 'release', side_effect=RuntimeError('404')), patch.object(self.updater, 'fetch') as fetch:
            with self.assertRaises(RuntimeError): self.updater.prepare({}, self.cancel, lambda _: None)
            fetch.assert_not_called()

    def test_backups_preserve_settings_without_telegram_secret(self):
        (self.base/'telegram').mkdir()
        (self.base/'settings.json').write_text('{"strategy":"general.bat"}')
        (self.base/'telegram'/'config.json').write_text('{"secret":"private"}')
        with zipfile.ZipFile(self.updater.backup_settings()) as z:
            self.assertEqual(z.namelist(), ['settings.json'])

    def test_empty_and_bad_repository(self):
        path=self.base/'channel.json'
        path.write_text('{"repository":"","channel":"stable"}')
        self.assertEqual(repository(path),'')
        path.write_text('{"repository":"owner/../evil","channel":"stable"}')
        with self.assertRaises(ValueError): repository(path)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        self.network='network-a'
        self.history=StrategyHistory(self.base, lambda:self.network)

    def test_success_then_untried_then_failure(self):
        self.history.record('bad',False);self.history.record('good',True)
        self.assertEqual(self.history.ranked(['bad','new','good'],'bad'),['good','new','bad'])
        self.history.record('good',False)
        self.assertEqual(self.history.ranked(['bad','new','good'])[0],'new')

    def test_networks_isolated_and_unknown_not_saved(self):
        self.history.record('b',True)
        self.network='network-b'
        self.assertEqual(self.history.ranked(['a','b'],'a'),['a','b'])
        before=self.history.path.read_bytes();self.network=''
        self.history.record('new',True)
        self.assertEqual(self.history.path.read_bytes(),before)

    def test_corrupt_history_is_recoverable(self):
        self.history.path.write_text('broken')
        self.assertEqual(self.history.ranked(['a','b'],'b'),['b','a'])
        self.history.record('a',True)
        self.assertEqual(self.history.ranked(['a','b'],'b')[0],'a')


class ReportTests(unittest.TestCase):
    def test_secrets_and_personal_paths_removed(self):
        value='tg://proxy?server=127.0.0.1&port=1443&secret=abc secret="xyz" Bearer abcdef C:\\Users\\Alice\\file 192.168.1.1 alice@example.org'
        text=redact(value)
        for private in ('secret=abc','xyz','abcdef','Alice','192.168.1.1','alice@example.org'):
            self.assertNotIn(private,text)

    def test_zip_contains_exactly_reviewed_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'report.zip'
            save_report(path, 'Отредактировано пользователем')
            with zipfile.ZipFile(path) as z:
                self.assertEqual(z.namelist(),['report.txt'])
                self.assertEqual(z.read('report.txt').decode(), 'Отредактировано пользователем')

    def test_report_does_not_include_raw_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);(base/'settings.json').write_text('PRIVATE_CONFIG')
            text=report_text(base,{'strategy':'general.bat'},[])
            self.assertNotIn('PRIVATE_CONFIG',text)
            self.assertIn('general.bat',text)

    def test_actionable_port_error(self):
        self.assertEqual(classify('Address already in use')[0],'port')

    def test_product_preferences_persist_separately(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);legacy=base/'settings.json';legacy.write_text('original')
            p=ProductSettings(base);p.set('onboarding_completed',True)
            self.assertTrue(ProductSettings(base).data['onboarding_completed'])
            self.assertEqual(legacy.read_text(),'original')


if __name__=='__main__':unittest.main()
