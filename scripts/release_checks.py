"""Offline release preflight and checksums; does not publish anything."""
import argparse
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from zapretdesk import __version__
from zapretdesk.app_updates import repository, version_tuple


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--public', action='store_true', help='Require configured update/support repository')
    parser.add_argument('--checksums', action='store_true')
    args = parser.parse_args()
    version_tuple(__version__)
    installer = (ROOT/'installer.iss').read_text('utf-8-sig')
    assert f'#define AppVersion "{__version__}"' in installer, 'Installer and application versions differ'
    for name in ('requirements-lock.txt', 'LICENSE', 'PRIVACY.md', 'THIRD-PARTY-NOTICES.md',
                 'TELEGRAM.md', 'PUBLIC-RELEASE.md', 'release-channel.json'):
        assert (ROOT/name).is_file(), 'Missing resource: '+name
    for line in (ROOT/'requirements-lock.txt').read_text().splitlines():
        if line.strip() and not line.startswith('#'):
            assert re.match(r'^[\w.-]+==[\w.+-]+(?:;.*)?$', line), 'Unpinned dependency: '+line
    repo = repository()
    if args.public:
        assert repo, 'Configure repository in release-channel.json before public release'
    print('Source preflight OK. Update repository:', repo or 'NOT CONFIGURED (local build only)')
    print('This check does NOT certify Windows behaviour, signing or license completeness.')
    if args.checksums:
        path = ROOT/'installer-output'/f'ZapretDesk-Setup-{__version__}-x64.exe'
        with path.open('rb') as f:
            digest = hashlib.file_digest(f, 'sha256').hexdigest()
        (path.parent/'SHA256SUMS.txt').write_text(f'{digest}  {path.name}\n', encoding='ascii')
        print('SHA256SUMS.txt created')


if __name__ == '__main__':
    main()
