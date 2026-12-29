import json
import shutil
import subprocess
from pathlib import Path
from uuid import UUID

import pytest


def test_request_keys_work_without_secure_context_uuid_api():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for the frontend JavaScript regression")
    script = """
const fs = require('node:fs');
const vm = require('node:vm');
const { webcrypto } = require('node:crypto');
const html = fs.readFileSync(process.argv[1], 'utf8');
const script = html.split('<script>')[1].split('const $=')[0];
const insecure = vm.createContext({
  crypto: { getRandomValues: webcrypto.getRandomValues.bind(webcrypto) }
});
vm.runInContext(script, insecure);
const fallback = vm.runInContext(
  'Array.from({length:64},()=>requestKey())', insecure
);
const sentinel = '151aaa62-ef16-47dc-9514-1251b9c3a566';
const secure = vm.createContext({ crypto: {
  randomUUID: () => sentinel,
  getRandomValues: () => { throw Error('Native UUID should be used'); }
}});
vm.runInContext(script, secure);
console.log(JSON.stringify({ fallback, native: vm.runInContext('requestKey()', secure) }));
"""
    frontend = Path(__file__).resolve().parents[1] / "index.html"
    result = subprocess.run(
        [node, "-e", script, str(frontend)],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    data = json.loads(result.stdout)
    assert data["native"] == "151aaa62-ef16-47dc-9514-1251b9c3a566"
    assert len(set(data["fallback"])) == 64
    assert all(str(UUID(value, version=4)) == value for value in data["fallback"])
