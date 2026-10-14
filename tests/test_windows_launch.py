"""Contract regression test; does not execute native Windows APIs."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from zapretdesk.windows import Engine


class LaunchTests(unittest.TestCase):
    def test_job_names_are_strings_unique_and_assigned_before_resume(self):
        names, events = [], []
        def create_job(security, name):
            if not isinstance(name, str):
                raise TypeError('None is not a valid string in this context')
            names.append(name)
            return object()
        job = SimpleNamespace(
            CreateJobObject=create_job,
            QueryInformationJobObject=lambda *a: {'BasicLimitInformation': {}},
            SetInformationJobObject=Mock(),
            AssignProcessToJobObject=lambda *a: events.append('assign'),
            JobObjectExtendedLimitInformation=9,
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE=8192)
        process = SimpleNamespace(
            STARTUPINFO=Mock(),
            CreateProcess=lambda *a: ('process', 'thread', 1, 2),
            ResumeThread=lambda *a: events.append('resume'))
        api = SimpleNamespace(CloseHandle=Mock())
        con = SimpleNamespace(CREATE_SUSPENDED=4, CREATE_NO_WINDOW=0x08000000,
                              CREATE_UNICODE_ENVIRONMENT=1024)
        cancel = Mock()
        cancel.is_set.return_value = False
        cancel.wait.return_value = False
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / 'general.bat').write_text('fixture')
            modules = {'win32api':api, 'win32con':con, 'win32job':job, 'win32process':process}
            with patch.dict(sys.modules, modules), \
                    patch('zapretdesk.windows.validate_bundle'), \
                    patch('zapretdesk.windows.system_exe', return_value='C:\\Windows\\System32\\cmd.exe'):
                for _ in range(2):
                    engine = Engine()
                    engine.assert_exclusive = Mock()
                    engine.stop = Mock()
                    engine.running = Mock(return_value=True)
                    engine.start(root, 'general.bat', cancel)
        self.assertEqual(len(set(names)), 2)
        self.assertTrue(all(name.startswith('ZapretDesk-') for name in names))
        self.assertEqual(events, ['assign', 'resume', 'assign', 'resume'])


if __name__ == '__main__':
    unittest.main()
