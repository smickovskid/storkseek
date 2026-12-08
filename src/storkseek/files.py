"""Exchange directory: saved downloads and uploads, signed download links, retention.

No parsing here: agents fetch the signed url and parse the file locally with their own tools."""

import base64
import hashlib
import hmac
import logging
import mimetypes
import os
import re
import stat
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import quote

log = logging.getLogger("storkseek.files")

FILES = Path(os.environ.get("FILES_DIR", "/data/files"))
PROFILE = Path(
    os.environ.get("PROFILE_DIR", "/data/profile")
)  # browser profile volume; here so oauth needn't import browser
# The URL users connect to: MCP, dashboard, MCP login (OAuth issuer) and file links. Default: this
# machine; behind your own HTTPS proxy, that proxy's URL.
PUBLIC_URL = (os.environ.get("PUBLIC_URL") or "http://localhost:8931").rstrip("/")
HOST_FILES_DIR = os.environ.get("HOST_FILES_DIR", "")
MAX_AGE = 7 * 86400
MAX_TOTAL = 2 * 1024**3
PUT_CAP = 25 * 1024**2


# Signed download links. Key derives from DASH_PASSWORD, like the session cookie: a password change
# voids old links.
def link_key(password: str) -> bytes:
    return hashlib.sha256(b"storkseek files:" + password.encode()).digest()


LINK_KEY = link_key(
    os.environ.get("DASH_PASSWORD", "")
)  # build_app sets it once it has the password
LINK_TTL = 3600
EXPORT_SUFFIX = ".secret.json"  # exported cookies: deleted after LINK_TTL
# File name -> saving session. A restart shows these as earlier sessions.
OWNER: dict[str, str] = {}
_exchange_lock = threading.Lock()


def safe_name(name: str) -> str:
    name = re.sub(r"[^\w.\- ()]", "_", Path(name or "").name).strip(" .")
    return name[:180] or "download"


def path_of(name: str) -> Path:
    path = FILES / safe_name(name)
    if not path.is_file():
        raise FileNotFoundError(f"No file {name!r} in the exchange dir; call files() to list it.")
    return path


def consume_text(name: str) -> str:
    """Read and remove a single-use exchange file, even if decoding fails."""
    with _exchange_lock:
        path = path_of(name)
        try:
            return path.read_text()
        finally:
            path.unlink(missing_ok=True)
            OWNER.pop(path.name, None)


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def store(tmp: Path, wanted: str, session: str | None = None) -> Path:
    """Move tmp into the exchange dir as wanted; same name and same bytes reuses the
    existing file. tmp is gone afterwards, also when this raises.
    """
    name = safe_name(wanted)
    # a numbered copy of an export stays *.secret.json, so retention still deletes it after LINK_TTL
    suffix = EXPORT_SUFFIX if name.endswith(EXPORT_SUFFIX) else Path(name).suffix
    stem = name.removesuffix(suffix)
    try:
        digest = _sha256(tmp)
        with _exchange_lock:
            for n in range(1, 1000):
                dest = FILES / (name if n == 1 else f"{stem}-{n}{suffix}")
                try:
                    os.link(tmp, dest)
                except FileExistsError:
                    if dest.stat().st_size != tmp.stat().st_size or _sha256(dest) != digest:
                        continue
                if session is not None:
                    OWNER[dest.name] = session
                return dest
        raise RuntimeError(f"too many files named {name}")
    finally:
        tmp.unlink(missing_ok=True)


def put(name: str, content_base64: str, session: str | None = None) -> Path:
    data = base64.b64decode(content_base64, validate=True)
    if len(data) > PUT_CAP:
        raise ValueError(f"{len(data)} bytes is over the {PUT_CAP} byte cap")
    tmp = FILES / f".put-{os.getpid()}-{time.monotonic_ns()}"
    tmp.write_bytes(data)
    return store(tmp, name, session)


def link_sig(name: str, exp: int) -> str:
    return hmac.new(LINK_KEY, f"{name}\n{exp}".encode(), "sha256").hexdigest()


def link_ok(name: str, exp: str, sig: str) -> bool:
    return (
        exp.isdigit()
        and int(exp) >= time.time()
        and hmac.compare_digest(sig, link_sig(name, int(exp)))
    )


def url(name: str) -> str:
    exp = int(time.time()) + LINK_TTL
    return f"{PUBLIC_URL}/files/{quote(name)}?exp={exp}&sig={link_sig(name, exp)}"


def meta(path: Path) -> str:
    st = path.stat()
    lines = [
        f"name: {path.name}",
        f"mime: {mimetypes.guess_type(path.name)[0] or 'application/octet-stream'}",
        f"size: {st.st_size}",
        f"sha256: {_sha256(path)}",
        f"url: {url(path.name)}  (valid 1 h, no token needed; files() gives a fresh one)",
    ]
    if HOST_FILES_DIR:
        lines.append(f"host_path: {HOST_FILES_DIR.rstrip('/')}/{path.name}")
    return "\n".join(lines)


def _scan(dots: bool = False) -> Iterator[tuple[Path, os.stat_result]]:
    """Regular files in FILES with one stat each. Dot files are in-flight temps (.dl-, .put-),
    skipped unless dots.
    """
    for p in FILES.iterdir():
        if dots or not p.name.startswith("."):
            try:
                st = p.stat()
            except FileNotFoundError:  # renamed or deleted since iterdir
                continue
            if stat.S_ISREG(st.st_mode):
                yield p, st


def listing() -> str:
    now = time.time()
    rows = sorted(_scan(), key=lambda r: r[1].st_mtime, reverse=True)
    if not rows:
        return "(exchange dir is empty)"
    return "\n".join(
        f"{p.name}\t{st.st_size} B\t{int((now - st.st_mtime) / 60)} min old\t{url(p.name)}"
        for p, st in rows
    )


def entries() -> list[dict]:
    """Exchange-dir files for the dashboard: name, size, owning session, seconds until age
    retention deletes it.
    """
    now = time.time()
    rows = [
        {
            "name": p.name,
            "size": st.st_size,
            "session": OWNER.get(p.name, ""),
            "expires_in": int(st.st_mtime + MAX_AGE - now),
            "mtime": st.st_mtime,
        }
        for p, st in _scan()
    ]
    return sorted(rows, key=lambda r: r["mtime"], reverse=True)


def total_bytes() -> int:
    return sum(st.st_size for _, st in _scan())


def retention(max_age: float | None = None, max_total: int | None = None) -> None:
    """Delete files older than max_age, then oldest first while the total is over max_total; an
    exported secret (*.secret.json) after LINK_TTL, so it never outlives its link. Counts in-
    flight dot files too: MAX_TOTAL bounds real disk use. Defaults are read per call: the
    dashboard settings change MAX_AGE and MAX_TOTAL at runtime.
    """
    max_age = MAX_AGE if max_age is None else max_age
    max_total = MAX_TOTAL if max_total is None else max_total
    now = time.time()
    with _exchange_lock:
        files = sorted(_scan(dots=True), key=lambda r: r[1].st_mtime)
        total = sum(st.st_size for _, st in files)
        for p, st in files:
            age = now - st.st_mtime
            if (
                age > max_age
                or total > max_total
                or (p.name.endswith(EXPORT_SUFFIX) and age > LINK_TTL)
            ):
                p.unlink(missing_ok=True)
                OWNER.pop(p.name, None)
                total -= st.st_size
                log.info("retention deleted %s", p.name)
