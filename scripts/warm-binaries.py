#!/usr/bin/env python3
"""Download and cache tool binaries declared in overunity.yaml warm-binaries.

Each entry: { name, url, extract (filename in tarball), dest (install path) }
Binaries are saved to ~/.overunity-bin-cache for restoration in level jobs.
"""
import json
import os
import subprocess
import sys
import tempfile

bins = json.loads(os.environ.get('OVERUNITY_WARM_BINARIES', '[]'))
if not bins:
    sys.exit(0)

cache_dir = os.path.expanduser('~/.overunity-bin-cache')
os.makedirs(cache_dir, exist_ok=True)

for b in bins:
    name = b['name']
    url = b['url']
    extract = b.get('extract', name)

    cached = os.path.join(cache_dir, name)
    if os.path.exists(cached):
        print(f'  {name}: already cached')
        continue

    print(f'  {name}: downloading from {url}')
    with tempfile.NamedTemporaryFile(suffix='.tar.gz', delete=False) as tmp:
        tmp_path = tmp.name

    try:
        subprocess.run(['curl', '-sSL', '-o', tmp_path, url], check=True)
        subprocess.run(['tar', 'xz', '-C', cache_dir, extract, '-f', tmp_path], check=True)
        # Rename to canonical name if extract differs
        extracted = os.path.join(cache_dir, extract)
        if extract != name and os.path.exists(extracted):
            os.rename(extracted, cached)
        os.chmod(cached, 0o755)
        print(f'  {name}: cached to {cached}')
    except subprocess.CalledProcessError as e:
        print(f'  {name}: FAILED — {e}', file=sys.stderr)
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
