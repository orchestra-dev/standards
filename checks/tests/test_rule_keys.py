from hashlib import sha256
from pathlib import Path

from checks.runtime.rule_keys import remembered


def test_a_malformed_key_with_an_intact_checksum_is_a_cache_miss(
    tmp_path: Path,
) -> None:
    payload = ('{"' + "a" * 128 + '":"invalid"}').encode()
    path = tmp_path / "keys"
    _ = path.write_bytes(sha256(payload).hexdigest().encode() + b"\n" + payload)
    assert not remembered(path)


def test_a_truncated_key_cache_is_a_cache_miss(tmp_path: Path) -> None:
    path = tmp_path / "keys"
    _ = path.write_bytes(b"truncated")
    assert not remembered(path)
