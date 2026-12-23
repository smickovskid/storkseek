import base64
import hashlib
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from storkseek import files


@pytest.fixture(autouse=True)
def exchange(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "FILES", tmp_path)
    return tmp_path


def test_meta_and_listing_carry_signed_links(exchange):
    (exchange / "paper.pdf").write_bytes(b"%PDF-1.4 x")
    meta = files.meta(files.path_of("paper.pdf"))
    assert "mime: application/pdf" in meta
    assert "size: 10" in meta
    assert "/files/paper.pdf?exp=" in meta
    assert "/files/paper.pdf?exp=" in files.listing()


def test_path_of_blocks_traversal(exchange, monkeypatch):
    monkeypatch.setattr(files, "FILES", exchange / "inside")
    (exchange / "inside").mkdir()
    (exchange / "outside.txt").write_text("x")  # exists, so only safe_name refuses it
    with pytest.raises(FileNotFoundError):
        files.path_of("../outside.txt")


def test_a_numbered_export_is_still_a_secret(exchange):
    """A second export in the same second keeps the .secret.json ending retention deletes by."""
    for body in ("a", "b"):
        tmp = exchange / f".dl-{body}"
        tmp.write_text(body)
        last = files.store(tmp, "storage-example.com-20261204120000.secret.json")
    assert last.name == "storage-example.com-20261204120000-2.secret.json"


def test_store_removes_its_temp_file_when_it_fails(exchange, monkeypatch):
    tmp = exchange / ".dl-x"
    tmp.write_text("x")
    monkeypatch.setattr(files.os, "link", lambda *_: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        files.store(tmp, "a.txt")
    assert not tmp.exists()


def test_store_dedupes_by_content(exchange):
    def tmp(data):
        p = exchange / f".t{time.monotonic_ns()}"
        p.write_bytes(data)
        return p

    a = files.store(tmp(b"one"), "doc.pdf")
    assert files.store(tmp(b"one"), "doc.pdf") == a  # same bytes: reuse
    assert files.store(tmp(b"two"), "doc.pdf").name == "doc-2.pdf"


def test_concurrent_saves_and_owner_retention(exchange, monkeypatch):
    monkeypatch.setattr(files, "OWNER", {})
    barrier = Barrier(4)

    def save(i):
        tmp = exchange / f".tmp-{i}"
        tmp.write_text(str(i))
        barrier.wait()
        return files.store(tmp, "same.txt", str(i))

    with ThreadPoolExecutor(max_workers=4) as workers:
        saved = list(workers.map(save, range(4)))
    assert [p.read_text() for p in saved] == list("0123")
    assert [files.OWNER[p.name] for p in saved] == list("0123")
    assert files.consume_text(saved[0].name) == "0"
    assert saved[0].name not in files.OWNER
    files.retention(max_total=0)
    assert files.OWNER == {}


def test_put_cap(exchange, monkeypatch):
    monkeypatch.setattr(files, "PUT_CAP", 3)
    assert files.put("ok.txt", base64.b64encode(b"abc").decode()).read_bytes() == b"abc"
    big = base64.b64encode(b"abcd").decode()
    with pytest.raises(ValueError):
        files.put("big.txt", big)


def test_retention(exchange):
    old, mid, new = (exchange / n for n in ("old", "mid", "new"))
    for i, p in enumerate((old, mid, new)):
        p.write_bytes(b"x" * 10)
        os.utime(p, (time.time() - 1000 + i * 100,) * 2)
    os.utime(old, (time.time() - 10_000,) * 2)
    files.retention(max_age=5000, max_total=10)  # old: too old; then mid: total 20 > 10
    assert sorted(p.name for p in exchange.iterdir()) == ["new"]


def test_dot_files_hidden_from_readouts_but_count_for_retention(exchange):
    (exchange / "x.txt").write_bytes(b"x" * 30)
    (exchange / ".put-1-2").write_bytes(b"y" * 20)  # in-flight temp, as put() and _save() write
    assert ".put" not in files.listing()
    assert [e["name"] for e in files.entries()] == ["x.txt"]
    assert files.total_bytes() == 30
    files.retention(max_age=10**9, max_total=40)  # 50 B on disk > 40: the older one goes
    assert len(list(exchange.iterdir())) == 1


def test_meta_sha256_over_one_mib(exchange):
    data = os.urandom(3 * 1024**2 + 7)
    (exchange / "big.bin").write_bytes(data)
    assert f"sha256: {hashlib.sha256(data).hexdigest()}" in files.meta(files.path_of("big.bin"))


def test_retention_deletes_exported_secrets_after_their_link_expires(exchange):
    old = time.time() - files.LINK_TTL - 1
    for name in ("storage-a.secret.json", "paper.pdf"):
        (exchange / name).write_text("x")
        os.utime(exchange / name, (old, old))
    (exchange / "storage-b.secret.json").write_text("x")  # fresh: its link is still valid
    files.retention()
    assert sorted(p.name for p in exchange.iterdir()) == ["paper.pdf", "storage-b.secret.json"]
