"""Offline negative checks against an existing kit. No Arduino CLI or USB needed."""
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import release as r


def reject(action, *args):
    try:
        action(*args)
    except (ValueError, OSError):
        return
    raise AssertionError(f"{action.__name__} accepted invalid input")


def check(folder):
    doc = r.verify(folder)
    version, origin = doc["version"], doc["origin"]
    for bad in ("http://example.org", "https://host/", "https://user@host", "https://host:65536",
                "https://-host", "https://host/path", "https://host#hash", "https://host?query",
                "https://example.org\n", 'https://host"', "https://" + "a" * 57):
        reject(r.check_inputs, bad, version)
    longest = "https://" + "a" * 44 + ".example.org"
    assert len(longest) == 64
    r.check_inputs(longest, version)
    reject(r.check_inputs, longest.replace("https://", "https://x"), version)
    r.check_inputs("https://demo.example.org:8443", version)
    reject(r.check_inputs, origin, "20260230-1200")
    reject(r.manifest, folder, origin, "20000101-0000" if version != "20000101-0000" else "20000101-0001")
    reject(r.manifest, folder, "https://wrong.invalid" if origin != "https://wrong.invalid" else "https://other.invalid", version)
    reject(r.manifest, folder, origin, version, bytes(r.CAPACITY))
    with tempfile.TemporaryDirectory() as work:
        copy = shutil.copytree(folder, Path(work) / "kit")
        for path in copy.iterdir():
            data = path.read_bytes()
            path.unlink()
            reject(r.verify, copy)
            path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            reject(r.verify, copy)
            path.write_bytes(data)
        # Even a valid image digest must not let a debug or double-marked app through.
        app = copy / r.APP
        original = app.read_bytes()
        mark = f"WBTESTER:{version}:release;".encode()
        for replacement in (f"WBTESTER:{version}:debug;  ".encode(), mark + b"WBTESTER:       "):
            contents = original[:-32].replace(mark, replacement)
            app.write_bytes(contents + hashlib.sha256(contents).digest())
            reject(r.manifest, copy, origin, version)
        app.write_bytes(original)
        args = copy / "flash_args"
        lines = args.read_text().splitlines()
        for i in range(1, 5):
            moved = lines.copy()
            moved[i] = "0x2000 " + lines[i].split()[1]
            args.write_text("\n".join(moved) + "\n")
            reject(r.manifest, copy, origin, version)
    print("Verified kit, origin, version, merged image, offsets, missing and damaged files.", flush=True)
    subprocess.run(["node", r.HERE / "check.mjs", folder], check=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python3 check.py KIT_DIRECTORY")
    check(Path(sys.argv[1]))
