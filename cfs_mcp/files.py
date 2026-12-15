"""Private local storage. Parent directories must be under the operator's control."""

import os
import stat
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path


def check(ok, message):
    if not ok:
        raise ValueError(message)


def no_links(path):
    path = Path(path).expanduser().absolute()
    check(".." not in path.parts, "Use a path without '..'")
    # macOS temp directories use the system aliases /var and /tmp.
    if sys.platform == "darwin" and path.parts[1:2] in (("var",), ("tmp",)):
        prefix = Path("/") / path.parts[1]
        if prefix.is_symlink() and prefix.resolve() == Path("/private") / prefix.name:
            path = Path("/private", *path.parts[1:])
    for p in (path, *path.parents):
        check(
            not p.is_symlink() and not getattr(p, "is_junction", lambda: False)(),
            "Use a path without symbolic links or junctions",
        )
    return path


def private(path):
    path = no_links(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    check(stat.S_ISDIR(info.st_mode), "Expected directory")
    if os.name == "posix":
        check(
            info.st_uid == os.getuid() and not info.st_mode & 0o077,
            "Use a private directory owned by you (chmod 700)",
        )
    return path


def read(path, limit, *, internal=False):
    path = no_links(path)
    check(path.is_file(), "Expected an existing regular file")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    with os.fdopen(os.open(path, flags), "rb") as f:
        info = os.fstat(f.fileno())
        check(
            stat.S_ISREG(info.st_mode) and info.st_size <= limit,
            "Expected regular file within size limit",
        )
        if internal and os.name == "posix":
            check(
                info.st_uid == os.getuid() and not info.st_mode & 0o077,
                "Unsafe storage permissions",
            )
        data = f.read(info.st_size + 1)
        check(
            len(data) == info.st_size
            and os.fstat(f.fileno()).st_mtime_ns == info.st_mtime_ns,
            "Source changed during read",
        )
        return data


def sync_dir(path):
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


@contextmanager
def locked(path):
    path = no_links(path)
    flags = (
        os.O_CREAT
        | os.O_RDWR
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    with os.fdopen(os.open(path, flags, 0o600), "r+b") as f:
        info = os.fstat(f.fileno())
        check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "Invalid lock file")
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX)
        yield


def publish(dest, data, *, replace=False, deduplicate=False):
    dest = no_links(dest)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            if replace:
                os.replace(tmp, dest)
            else:
                try:
                    os.link(tmp, dest)
                except FileExistsError:
                    if not deduplicate:
                        raise
                    check(
                        read(dest, len(data), internal=True) == data,
                        "Existing file damaged",
                    )
        finally:
            f.close()
            tmp.unlink(missing_ok=True)
    sync_dir(dest.parent)
