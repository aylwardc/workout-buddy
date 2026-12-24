#!/usr/bin/env python3
"""Build or verify a first-install directory. Never opens a serial port."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
from datetime import datetime, timezone

HERE = Path(__file__).resolve().parent
STICK = HERE.parent
BOARD = "M5StickS3"
CHIP = "ESP32-S3"
FQBN = "esp32:esp32:esp32s3:FlashSize=8M,PartitionScheme=default_8MB,PSRAM=opi,CDCOnBoot=cdc,USBMode=hwcdc"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_inputs(origin, version):
    # Eight characters for the code, eight for /pair?c=. See tester_service.cpp.
    match = re.fullmatch(r"https://([a-z0-9.-]+)(?::([1-9][0-9]{0,4}))?", origin)
    require(match and len(origin) <= 64, "Use a lowercase HTTPS origin, at most 64 characters, without a trailing slash")
    host, port = match.groups()
    require(all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label) for label in host.split("."))
            and re.fullmatch(r"[a-z][a-z0-9-]*", host.split(".")[-1])
            and (not port or int(port) <= 65535), "Invalid DNS name or port")
    require(re.fullmatch(r"[0-9]{8}-[0-9]{4}", version), "Version must be YYYYMMDD-HHMM")
    return datetime.strptime(version, "%Y%m%d-%H%M").replace(tzinfo=timezone.utc)


def compile_sketch(work, origin, version):
    stamp = check_inputs(origin, version)
    targets = [line[5:] for line in (STICK / "board.conf").read_text().splitlines() if line.startswith("FQBN=")]
    require(targets == [FQBN],
            "Unexpected board.conf. Review board and layout before building")
    sketch = work / "stick"
    sketch.mkdir()
    for name in (HERE / "sketch.txt").read_text().splitlines():
        if name == "fonts_data.h":
            with (sketch / name).open("xb") as output:
                subprocess.run(["python3", "-IB", STICK / "tools/make_fonts.py"], stdout=output, check=True)
            continue
        src = STICK / name
        require(re.fullmatch(r"[a-z_0-9]+\.(h|cpp|ino|csv)", name) and not src.is_symlink()
                and name not in ("secrets.h", "build_time.h", "build_flavor.h"), "Unexpected sketch input")
        shutil.copyfile(src, sketch / name)
    (sketch / "build_flavor.h").write_text(f"""#pragma once
#define WB_TESTER 1
#define WB_TESTER_DEBUG 0
#define WB_MIC_TRIAL 0
#define WB_BENCH 0
#define WB_SERVICE_ORIGIN "{origin}"
#define WB_VERSION "{version}"
#define WB_FLAVOUR "release"
""")
    when = stamp.strftime("%b %d %Y %H:%M:%S")
    (sketch / "build_time.h").write_text(f'#pragma once\n#define BUILD_TIME "{when}"\n')
    build = work / "build"
    # Assertions can embed absolute source paths. The Arduino packages cache may
    # be a symlink to a preinstalled core outside the build user's home.
    data = Path(os.environ.get("ARDUINO_DIRECTORIES_DATA", Path.home() / ".arduino15"))
    packages = (data / "packages").resolve()
    flags = (f"-ffile-prefix-map={Path.home()}/= -ffile-prefix-map={work}/= "
             f"-ffile-prefix-map={packages}/=packages/")
    # The sketchbook can be outside HOME in a clean build. Map library
    # assertion paths as well as the core and generated sources.
    if os.environ.get("ARDUINO_DIRECTORIES_USER"):
        libs = (Path(os.environ["ARDUINO_DIRECTORIES_USER"]) / "libraries").resolve()
        flags += f" -ffile-prefix-map={libs}/=libraries/"
    cli = os.environ.get("ARDUINO_CLI", "arduino-cli")
    env = dict(os.environ, SOURCE_DATE_EPOCH=str(int(stamp.timestamp())), TZ="UTC", LC_ALL="C",
               ARDUINO_BUILD_CACHE_PATH=str(work / "cache"))
    subprocess.run([cli, "compile", "--jobs", "2", "--fqbn", FQBN, "--build-path", build,
                    "--build-property", "compiler.c.elf.extra_flags=-Wl,--strip-debug,--wrap=xTaskCreatePinnedToCore",
                    "--build-property", "compiler.c.extra_flags=" + flags,
                    "--build-property", "compiler.cpp.extra_flags=" + flags, sketch],
                   cwd=work, env=env, check=True)
    options = json.loads((build / "build.options.json").read_text())
    require(options["fqbn"] == FQBN, "Arduino built for a different board")
    sources = [Path(p) for p in json.loads((build / "libraries.cache").read_text())]
    require(any(p.as_posix().endswith("/esp32/hardware/esp32/4.0.0/cores/esp32") for p in sources),
            "Use esp32:esp32@4.0.0")
    for lib in ("M5Unified", "M5GFX"):
        props = [p.parent / "library.properties" for p in sources if p.parent.name == lib]
        require(len(props) == 1 and "version=0.3.1" in props[0].read_text().splitlines(),
                f"Use {lib}@0.3.1")
    return build


BOOT = "stick.ino.bootloader.bin"
TABLE = "stick.ino.partitions.bin"
SELECT = "boot_app0.bin"
APP = "stick.ino.bin"
IMAGES = (BOOT, TABLE, SELECT, APP)
CAPACITY = 8 * 1024 * 1024
BUNDLE_SHA = "d6a4b0b7c9b747a7370cfa976164a962f56332d5faa7c3b45cdb95a2a8b1d456"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def md5(data):
    # Used by Espressif for partition tables and the on-chip readback command.
    return hashlib.md5(data, usedforsecurity=False).digest()


def partitions(data):
    """Match the compiled table against this sketch's CSV, including both OTA slots."""
    specs = {("data", "nvs"): (1, 2), ("data", "ota"): (1, 0), ("app", "ota_0"): (0, 16),
             ("app", "ota_1"): (0, 17), ("data", "spiffs"): (1, 130), ("data", "coredump"): (1, 3)}
    rows = {}
    end = 0x9000
    with (STICK / "partitions.csv").open() as source:
        for row in csv.reader(line for line in source if line.strip() and not line.startswith("#")):
            name, kind, sub, offset, size = map(str.strip, row)
            start, length = int(offset, 0), int(size, 0)
            require(start >= end and length > 0 and start + length <= CAPACITY, "Invalid partition range")
            end = start + length
            entry = struct.pack("<HBBII16sI", 0x50aa, *specs[kind, sub], start, length, name.encode(), 0)
            i = 32 * len(rows)
            require(data[i:i+32] == entry, f"Built partition {name} differs from partitions.csv")
            rows[name] = dict(offset=start, size=length, type=kind, subtype=sub)
    i = 32 * len(rows)
    checksum = b"\xeb\xeb" + b"\xff" * 14 + md5(data[:i])
    require(data[i:i+32] == checksum and not data[i+32:].strip(b"\xff"), "Bad partition table checksum or extra entries")
    return rows


def manifest(folder, origin, version, merged=None):
    check_inputs(origin, version)
    flags, *lines = (folder / "flash_args").read_text().splitlines()
    require(flags.split() == "--flash-mode dio --flash-freq 80m --flash-size 8MB".split(),
            "Unexpected flash settings")
    require(len(lines) == len(IMAGES), "Expected four flash components")
    table = partitions((folder / TABLE).read_bytes())
    ota, app = table["otadata"], table["app0"]
    expected = [0, 0x8000, ota["offset"], app["offset"]]
    limits = [0x8000, 0x1000, ota["size"], min(app["size"], table["app1"]["size"])]
    parts = []
    combined = bytearray(b"\xff" * CAPACITY)
    for line, filename, start, limit in zip(lines, IMAGES, expected, limits):
        addr, path = line.split()
        offset = int(addr, 0)
        require(path == filename and offset == start, f"Wrong flash entry for {filename}")
        data = (folder / filename).read_bytes()
        require(0 < len(data) <= limit and len(data) % 4 == 0, f"Invalid size for {filename}")
        if filename in (BOOT, APP):
            require(data[:1] == b"\xe9" and data[2:4] == b"\x02\x3f" and data[12:14] == b"\x09\x00"
                    and data[23:24] == b"\x01" and hashlib.sha256(data[:-32]).digest() == data[-32:],
                    f"Invalid ESP32-S3 image or SHA-256 in {filename}")
        if filename == SELECT:
            require(len(data) == limit, "Incomplete initial OTA selector")
        if filename == APP:
            mark = f"WBTESTER:{version}:release;".encode()
            require(data.count(b"WBTESTER:") == 1 and mark in data, "Wrong version or flavour")
            require(origin.encode() + b"\0" in data, "Missing configured service origin")
            require(not any(p in data for p in (b"/home/", b"/Users/", b"/tmp/")), "Local build path in application")
        parts.append(dict(path=path, offset=offset, size=len(data), sha256=sha(data), md5=md5(data).hex()))
        combined[offset:offset+len(data)] = data
    if merged is not None:
        require(merged == combined, "Flash components differ from the Arduino merged image")
    return dict(name="Workout Buddy", board=BOARD, version=version, origin=origin, fqbn=FQBN,
                flash=flags, partitions=table, mergedSha256=sha(combined),
                builds=[dict(chipFamily=CHIP, parts=parts)])


def page(manifest_bytes):
    # The phone can open coach setup even without Web Serial. Use only the
    # checked HTTPS origin and release stamp from this exact firmware kit.
    doc = json.loads(manifest_bytes)
    check_inputs(doc["origin"], doc["version"])
    return ((HERE / "index.html").read_text().replace("@MANIFEST_SHA256@", sha(manifest_bytes))
            .replace("@SERVICE@", doc["origin"]).replace("@VERSION@", doc["version"]))


def checksums(folder):
    return "".join(f"{sha(p.read_bytes())}  {p.name}\n"
                   for p in sorted(folder.iterdir()) if p.name != "SHA256SUMS")


def verify(folder):
    files = {*IMAGES, "flash_args", "manifest.json", "index.html", "install.mjs",
             "esptool.mjs", "NOTICE.txt", "SHA256SUMS"}
    require({p.name for p in folder.iterdir()} == files and
            all(p.is_file() and not p.is_symlink() for p in folder.iterdir()), "Missing or unexpected release file")
    raw = (folder / "manifest.json").read_bytes()
    doc = json.loads(raw)
    require(doc == manifest(folder, doc["origin"], doc["version"]), "Manifest does not match the images")
    require((folder / "index.html").read_text() == page(raw), "Installer does not match this manifest")
    require((folder / "install.mjs").read_bytes() == (HERE / "install.mjs").read_bytes(), "Installer script changed")
    require(sha((folder / "esptool.mjs").read_bytes()) == BUNDLE_SHA, "Wrong esptool-js bundle")
    require((folder / "SHA256SUMS").read_text() == checksums(folder), "Checksum mismatch")
    return doc


def package(build, output, origin, version):
    doc = manifest(build, origin, version, (build / "stick.ino.merged.bin").read_bytes())
    modules = HERE / "node_modules"
    with tempfile.TemporaryDirectory(dir=output.parent) as stage:
        folder = Path(stage) / "kit"
        folder.mkdir()
        for name in (*IMAGES, "flash_args"):
            shutil.copyfile(build / name, folder / name)
        raw = (json.dumps(doc, indent=2) + "\n").encode()
        (folder / "manifest.json").write_bytes(raw)
        (folder / "index.html").write_text(page(raw))
        shutil.copyfile(HERE / "install.mjs", folder / "install.mjs")
        shutil.copyfile(modules / "esptool-js/bundle.js", folder / "esptool.mjs")
        with (folder / "NOTICE.txt").open("w") as notice:
            print("Browser installer • esptool-js 0.7.1 © 2023 Espressif Systems (Shanghai) Co. Ltd.", file=notice)
            for license in ("esptool-js/LICENSE", "pako/LICENSE", "atob-lite/LICENSE.md"):
                print("\n", license, "\n", (modules / license).read_text(), file=notice)
            zlib = (modules / "pako/lib/zlib/deflate.js").read_text()
            header = zlib.split("\n\n", 2)[1]
            require(header.startswith("// (C) 1995-2013 Jean-loup Gailly and Mark Adler")
                    and header.endswith("removed or altered from any source distribution.")
                    and all(line.startswith("//") for line in header.splitlines()), "Review pako zlib notice")
            print("\npako/lib/zlib/deflate.js\n", header, file=notice)
        (folder / "SHA256SUMS").write_text(checksums(folder))
        verify(folder)
        require(not output.exists(), "Choose a new output directory")
        folder.rename(output)
    return doc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    build = commands.add_parser("build")
    build.add_argument("--origin", required=True)
    build.add_argument("--version", required=True)
    build.add_argument("directory", type=Path)
    commands.add_parser("verify").add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        output = args.directory.absolute()
        if args.action == "verify":
            doc = verify(output)
        else:
            check_inputs(args.origin, args.version)
            require(not output.exists(), "Choose a new output directory")
            require((HERE / "node_modules/esptool-js/bundle.js").is_file(), "Run npm ci --ignore-scripts first")
            output.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="wb-install-") as work:
                folder = compile_sketch(Path(work), args.origin, args.version)
                doc = package(folder, output, args.origin, args.version)
        print(f"Verified {BOARD} {doc['version']} for {doc['origin']} in {output}")
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"First install failed: {exc}\n")


if __name__ == "__main__":
    main()
