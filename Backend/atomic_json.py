"""Whole JSON snapshots with bounded retries for Windows reader sharing locks."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import time


def write_json(path, value):
    # Serialize first: invalid data must leave the previous snapshot untouched.
    content = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
                dir=path.parent, prefix='.' + path.name + '.', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        for retry in range(9):
            try:
                os.replace(temporary, path)
                return
            except OSError as exc:
                sharing_lock = getattr(exc, 'winerror', None) in {5, 32, 33}
                if not sharing_lock or retry == 8:
                    raise
                time.sleep(min(.01 * 2 ** retry, .25))
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass  # Cleanup cannot replace the actual write error.
