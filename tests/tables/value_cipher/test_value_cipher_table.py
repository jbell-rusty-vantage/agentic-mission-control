"""Defect: a sealed value opens under another row, or under another key (10, 18.4, `value_cipher`).

Each case seals one value with a fixed nonce for (tenant, name) and opens the bytes as the case
says: the same row, another name, another tenant, or another key's id. The runner computes no
expected value: a case states whether the open succeeds.
"""

import base64
import json
from pathlib import Path
from uuid import UUID

import pytest
import yaml

from mission_control.adapters.secret_store.value_cipher import ValueCipher
from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.application.ports.secret_store_port import CipherFailed
from mission_control.domain.surface.edge_types import TenantId

CASES = sorted(Path(__file__).with_name("cases").glob("*.yaml"))
KEY = base64.b64encode(bytes(range(32))).decode()


def key_file(tmp_path: Path, key_id: str) -> Path:
    """Create a fixture key private to its owner, as the cipher requires on POSIX."""
    path = tmp_path / f"{key_id}.json"
    path.write_text(json.dumps({"key_id": key_id, "key": KEY}), encoding="utf-8")
    path.chmod(0o600)
    return path.resolve()


@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_case(path: Path, tmp_path: Path) -> None:
    case = yaml.safe_load(path.read_text(encoding="utf-8"))
    cipher = ValueCipher(key_file(tmp_path, "k1"), lambda: bytes(12))
    sealed_at = BlobScope(TenantId(UUID(case["sealed"]["tenant"])), "app")
    sealed, key_id = cipher.seal(sealed_at, case["sealed"]["name"], case["value"])
    assert key_id == "k1" and len(sealed) == 12 + len(case["value"].encode()) + 16
    opened = case["opened"]
    reader = (
        cipher
        if opened.get("key_id", "k1") == "k1"
        else ValueCipher(key_file(tmp_path, opened["key_id"]), lambda: bytes(12))
    )
    scope = BlobScope(TenantId(UUID(opened["tenant"])), "app")
    if case["expect"] == "opens":
        assert reader.open(scope, opened["name"], sealed, key_id) == case["value"]
    else:
        with pytest.raises(CipherFailed):
            reader.open(scope, opened["name"], sealed, key_id)
