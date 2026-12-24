"""Private first-install kit. The operator verifies the build with stick/install/release.py
before publishing it. Recheck its contents and service here, including on direct downloads.
"""
import hashlib
import json
import os
import re
import stat

import releases

BASE = os.environ['TESTERS_BASE']
OWNER = 0
IMAGES = {
    'stick.ino.bootloader.bin': (0, 0x8000),
    'stick.ino.partitions.bin': (0x8000, 0x1000),
    'boot_app0.bin': (0xe000, 0x2000),
    'stick.ino.bin': (0x10000, releases.SLOT),
}
FILES = {
    **{name: ('application/octet-stream', limit) for name, (_, limit) in IMAGES.items()},
    'index.html': ('text/html; charset=utf-8', 64 * 1024),
    'manifest.json': ('application/json; charset=utf-8', 64 * 1024),
    'install.mjs': ('text/javascript; charset=utf-8', 64 * 1024),
    'esptool.mjs': ('text/javascript; charset=utf-8', 2 * 1024 * 1024),
    'NOTICE.txt': ('text/plain; charset=utf-8', 128 * 1024),
    'SHA256SUMS': ('text/plain; charset=utf-8', 4096),
    'flash_args': ('text/plain; charset=utf-8', 4096),
}
PATHS = {'/install/' + name: name for name in FILES}
PATHS['/install/'] = 'index.html'


def _trusted(fd):
    info = os.fstat(fd)
    if info.st_uid != OWNER or info.st_mode & 0o022:
        raise ValueError('unsafe kit permissions')
    return info


def _read(directory, name, limit):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        info = _trusted(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= limit:
            raise ValueError('unsafe kit file')
        data = os.read(fd, info.st_size)
        if len(data) != info.st_size:
            raise ValueError('incomplete kit file')
        return data
    finally:
        os.close(fd)


def _snapshot():
    # Hold one directory across a release switch. Never open a name from a URL or manifest.
    flags = os.O_DIRECTORY | os.O_NOFOLLOW
    base = os.open(BASE, os.O_PATH | flags)
    try:
        _trusted(base)
        directory = os.open('installer', os.O_RDONLY | flags, dir_fd=base)
    finally:
        os.close(base)
    try:
        _trusted(directory)
        if set(os.listdir(directory)) != FILES.keys():
            raise ValueError('unexpected kit contents')
        return {name: _read(directory, name, limit) for name, (_, limit) in FILES.items()}
    finally:
        os.close(directory)


def _verify(files, origin):
    sums = {name: hashlib.sha256(data).hexdigest() for name, data in files.items() if name != 'SHA256SUMS'}
    if files['SHA256SUMS'] != ''.join(f'{sums[k]}  {k}\n' for k in sorted(sums)).encode():
        raise ValueError('wrong kit checksums')
    doc = json.loads(files['manifest.json'])
    version, _ = releases.check(files['stick.ino.bin'])
    if (not re.fullmatch(r'https://[a-z0-9.-]+(?::[0-9]{1,5})?', origin) or doc['origin'] != origin or
            origin.encode() + b'\0' not in files['stick.ino.bin'] or doc['version'] != version or
            doc['board'] != 'M5StickS3'):
        raise ValueError('wrong service or release')
    parts = []
    for name, (offset, _) in IMAGES.items():
        data = files[name]
        parts.append(dict(path=name, offset=offset, size=len(data), sha256=sums[name],
                          md5=hashlib.md5(data, usedforsecurity=False).hexdigest()))
    if doc['builds'] != [dict(chipFamily='ESP32-S3', parts=parts)]:
        raise ValueError('wrong flash layout or images')
    page = files['index.html'].decode()
    if (f'data-manifest="{sums["manifest.json"]}"' not in page or
            f'href="{origin}/today?setup=1"' not in page or f'id="origin">{origin}<' not in page or
            f'id="version">{version}<' not in page or b'credentials: "same-origin"' not in files['install.mjs']):
        raise ValueError('incompatible installer')


def asset(path, origin):
    """Return only bytes from the checked snapshot. No path or validation details on failure."""
    name = PATHS.get(path)
    if name is None:
        return None
    try:
        files = _snapshot()
        _verify(files, origin)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return None
    return files[name], FILES[name][0]
