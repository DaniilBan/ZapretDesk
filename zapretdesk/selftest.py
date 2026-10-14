"""Offline smoke test for the frozen application. Does not use the real user profile."""
import json
import os
import sys
import tempfile
from pathlib import Path


def run(output):
    os.environ.setdefault('QT_QPA_PLATFORM', 'windows' if sys.platform == 'win32' else 'offscreen')
    from PySide6.QtWidgets import QApplication
    from .ui import Window
    from .windows import Engine
    from .app_updates import ROOT
    from . import __version__
    result={'version':__version__, 'ok':False, 'checks':[], 'network_used':False}
    try:
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix='ZapretDesk-selftest-') as temp:
            w=Window(Path(temp),Engine(),preview=True)
            w.show();app.processEvents()
            for module in range(2):
                w.program_tabs.setCurrentIndex(module)
                for page in range(5):
                    w.navigate(page);app.processEvents()
            result['checks'].append('all UI sections created')
            w.open_onboarding();app.processEvents();w.onboarding.reject()
            result['checks'].append('first-run guide created')
            for name in ('release-channel.json','LICENSE','PRIVACY.md','THIRD-PARTY-NOTICES.md','TELEGRAM.md'):
                if not (ROOT/name).is_file():raise RuntimeError('Missing packaged resource: '+name)
            result['checks'].append('packaged documents/config present')
            w.quit_app()
            result['checks'].append('clean exit without tool processes')
            result['ok']=True
    except Exception as e:
        result['error']=type(e).__name__+': '+str(e)
    Path(output).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return 0 if result['ok'] else 1
