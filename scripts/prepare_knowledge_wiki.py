#!/usr/bin/env python3
"""Prepare a review-only Wiki export from a clean, approved Git revision."""
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path
from urllib.parse import quote, unquote

ROOT = Path(__file__).resolve().parents[1]
PAGES = [
 'docs/index.md','docs/getting-started/first-night.md','docs/getting-started/observatory.md',
 'docs/user-guide/explore.md','docs/user-guide/picture-perfect.md','docs/workflows/larger-regions.md',
 'docs/user-guide/mission-control.md','docs/user-guide/projects.md','docs/workflows/continue-photo.md',
 'docs/advanced/coverage.md','docs/workflows/import-exposures.md','docs/user-guide/workbench.md',
 'docs/user-guide/holodeck.md','docs/user-guide/administration.md','docs/troubleshooting/recovery.md',
 'docs/reference/terms.md','docs/field-guides/index.md','docs/field-guides/prepare-observe.md',
 'docs/field-guides/framing-continuation.md','docs/reference/documentation-process.md',
 'docs/reference/showcase-opportunities.md','docs/reference/synthetic-examples.md',
 'docs/reference/wish.md','docs/reference/night-choreographer.md','docs/reference/magic.md',
 'docs/reference/weather-intelligence.md','docs/reference/clear-horizon.md',
 'docs/reference/filesystem-lifecycle.md','docs/field-guides/first-light.md',
 'docs/alpha-4-release.md','docs/reference/alpha-5-release.md',
 'docs/reference/alpha-6-release.md','docs/reference/alpha-7-release.md','docs/user-guide/equipment.md',
 'docs/independent-observing.md','docs/offline-pointing.md','docs/roadmap.md']
NAMES = {p: ('Home' if p == 'docs/index.md' else p[5:-3].replace('/','--')) + '.md' for p in PAGES}
LINK = re.compile(r'(!?\[[^\]]*\]\()([^\s)]+)(\))')

def main():
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--commit',required=True,help='approved 40-character commit SHA')
 parser.add_argument('--output',required=True,help='new, empty output directory outside the repository')
 args=parser.parse_args()
 if not re.fullmatch('[0-9a-f]{40}',args.commit):parser.error('provide a full lowercase commit SHA')
 actual=subprocess.check_output(['git','rev-parse',args.commit+'^{commit}'],cwd=ROOT,text=True).strip()
 if actual != args.commit:parser.error('commit does not resolve exactly')
 out=Path(args.output).resolve()
 if out==ROOT or ROOT in out.parents:parser.error('output must be outside the repository')
 if out.exists() and any(out.iterdir()):parser.error('output directory must be empty')
 out.mkdir(parents=True,exist_ok=True)
 def blob(path):
  return subprocess.check_output(['git','show',f'{args.commit}:{path}'],cwd=ROOT)
 def rewrite(match,src):
  raw=match.group(2)
  if raw.startswith(('#','https://','http://','mailto:')):return match.group(0)
  path,sep,anchor=raw.partition('#')
  resolved=(ROOT/Path(src).parent/unquote(path)).resolve()
  try: rel=resolved.relative_to(ROOT).as_posix()
  except ValueError:raise ValueError(f'link escapes repository: {src}: {raw}')
  blob(rel) # Fail closed if target is absent in the approved commit.
  target=NAMES.get(rel)
  if target:
   target='https://github.com/lselinger/asterielle/wiki/'+quote(target[:-3],safe='-')
  else:
   kind='raw' if match.group(1).startswith('!') else 'blob'
   target=f'https://github.com/lselinger/asterielle/{kind}/{args.commit}/'+quote(rel,safe='/')
  if sep:target+='#'+anchor
  return match.group(1)+target+match.group(3)
 entries=[]
 for src in PAGES:
  content=blob(src).decode('utf-8')
  content=LINK.sub(lambda m:rewrite(m,src),content)
  notice=f'\n> Derived from the [canonical source](https://github.com/lselinger/asterielle/blob/{args.commit}/{src}) at `{args.commit}`.\n'
  pos=content.find('\n')
  content=content[:pos+1]+notice+content[pos+1:]
  data=content.encode('utf-8');(out/NAMES[src]).write_bytes(data)
  entries.append({'source':src,'page':NAMES[src],'sha256':hashlib.sha256(data).hexdigest()})
 (out/'manifest.json').write_text(json.dumps({'commit':args.commit,'pages':entries},indent=2)+'\n')
 print(f'Prepared {len(entries)} pages in {out}. Review only; nothing published.')
if __name__=='__main__':main()
