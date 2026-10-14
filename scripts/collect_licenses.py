"""Collect license files and package metadata from the actual build environment."""
import importlib.metadata as m
import json
import re
import shutil
import sys
import sysconfig
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'licenses'
OUT.mkdir(exist_ok=True)
for candidate in (Path(sys.base_prefix)/'LICENSE.txt', Path(sysconfig.get_path('stdlib'))/'LICENSE.txt'):
    if candidate.is_file():
        shutil.copy2(candidate,OUT/'Python-LICENSE.txt')
        break
records=[]
for dist in sorted(m.distributions(),key=lambda d:d.metadata['Name'].lower()):
    name=dist.metadata['Name']
    if name.lower() in ('pip',):continue
    safe=re.sub(r'[^A-Za-z0-9_.-]','_',name)
    dest=OUT/safe
    if dest.exists():shutil.rmtree(dest)
    dest.mkdir()
    copied=[]
    for path in dist.files or []:
        if any(part.lower().startswith(('license','copying','notice','copyright')) for part in path.parts):
            source=Path(dist.locate_file(path))
            if source.is_file() and source.stat().st_size < 2_000_000:
                target=dest/str(path).replace('/','__').replace('\\','__')
                shutil.copy2(source,target);copied.append(target.name)
    meta={'name':name,'version':dist.version,'license':dist.metadata.get('License-Expression') or dist.metadata.get('License'),
          'sources':dist.metadata.get_all('Project-URL') or [dist.metadata.get('Home-page','')], 'license_files':copied}
    (dest/'metadata.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
    records.append(meta)
(OUT/'manifest.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
print('License metadata collected for',len(records),'distributions')
