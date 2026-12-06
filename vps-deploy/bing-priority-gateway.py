#!/usr/bin/python3
"""Forced SSH command for NeoHeart's snapshot and weekly Bing selection."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

SNAPSHOT = Path('/var/lib/neoheart-seo-sync/neoheart.json')
PRIORITY = Path('/var/lib/neoheart-bing-priority/priority.txt')
REGISTERED = Path('/usr/local/share/neoheart-seo/bing-registered.txt')
MAX_INPUT = 96 * 1024


def read_selection():
    content = PRIORITY.read_bytes()
    return dict(revision=hashlib.sha256(content).hexdigest(), keywords=content.decode().splitlines())


def save_selection(request, candidates):
    selection = request.get('keywords')
    if (not isinstance(selection, list) or len(selection) != 30
            or not all(isinstance(word, str) and word in candidates for word in selection)
            or len(set(selection)) != 30):
        return dict(error='invalid_selection')
    with PRIORITY.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if request.get('revision') != read_selection()['revision']:
            return dict(error='selection_changed')
        with tempfile.NamedTemporaryFile(dir=PRIORITY.parent, delete=False) as stream:
            staged = Path(stream.name)
            try:
                stream.write(('\n'.join(selection) + '\n').encode())
                stream.flush()
                os.fchmod(stream.fileno(), 0o640)
                staged.replace(PRIORITY)
            finally:
                staged.unlink(missing_ok=True)
    return read_selection()


def main():
    command = os.environ.get('SSH_ORIGINAL_COMMAND', '')
    if not command:
        os.execl('/bin/cat', 'cat', str(SNAPSHOT))
    if command not in ('bing-priority-read', 'bing-priority-write'):
        raise SystemExit('Unsupported operation')
    candidates = list(dict.fromkeys(REGISTERED.read_text(encoding='utf-8').splitlines()))
    if command == 'bing-priority-read':
        result = dict(read_selection(), candidates=candidates)
    else:
        data = sys.stdin.buffer.read(MAX_INPUT + 1)
        request = json.loads(data) if len(data) <= MAX_INPUT else None
        result = save_selection(request, set(candidates)) if isinstance(request, dict) else dict(error='invalid_request')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
