# Third-party components

The [Workout Buddy license](LICENSE) covers the original material in this source archive. The projects below keep their own terms. Download dependencies separately. No wheels, npm modules, font files, generated glyph arrays, Arduino libraries, hardware designs or compiled images are in the archive.

## Service and tools

| Input used | Where it enters the build | Where to check its notices |
| --- | --- | --- |
| Python 3.12 | Service, analysis and build tools | Python installation and standard library notices |
| NumPy 2.5.5 | Measurement and generated waveform, pinned in [requirements.txt](deploy/requirements.txt) | Installed distribution metadata and its licenses directory, including bundled libraries |
| Pillow 12.3.0 | [Font generator](stick/tools/make_fonts.py) | Pillow metadata lists MIT-CMU and includes PIL and Pillow notices |
| Arduino CLI 1.6.0 | Local build tool | Arduino CLI distribution |
| Node.js 22 and npm 10 | Installer dependencies and simulated USB tests | Installed Node.js and npm distributions |

## Optional local training

The [learning environment](learning/requirements.txt) uses NumPy and PyTorch. Tests used PyTorch 2.15.0+cpu. Consult the installed torch distribution’s LICENSE and component notices for the build you use. The C++17 example uses the standard library. No PyTorch distribution, third-party datasets or learned parameters are bundled.

## Firmware inputs

The [build instructions](stick/install/README.md#build-an-independent-kit) identify the core, libraries, package index and build commands. Review all linked and embedded components before distributing a kit.

- The Arduino ESP32 4.0.0 core package metadata lists LGPL-2.1-or-later. Inventory the toolchain libraries, ESP-IDF components, bootloader and OTA image separately.
- The M5Unified and M5GFX 0.3.1 top-level license files each credit M5Stack, copyright 2021, under MIT. Check their component-specific notices as well.
- Liberation Sans Regular and Bold 2.1.5 supply the glyphs. The fonts-liberation package credits Google Corporation (2010, digitized data) and Red Hat, Inc. (2012), lists reserved names and includes SIL Open Font License 1.1. The generator rasterizes a subset at build time. Check the installed package copyright file and review the resulting arrays separately.

## Browser installer

The [npm lockfile](stick/install/package-lock.json) records exact tarball URLs, integrity values and license identifiers. The kit copies the esptool-js bundle unchanged. Its generated NOTICE.txt includes the following material from the installed packages.

| Package | Metadata | Notice source |
| --- | --- | --- |
| esptool-js 0.7.1 | Apache-2.0 | Espressif Systems attribution and LICENSE |
| atob-lite 2.0.0 | MIT | LICENSE.md |
| pako 2.2.0 | MIT AND Zlib | LICENSE and the zlib notice in lib/zlib/deflate.js |

The browser notice covers only that part of the kit. Before sharing binaries, review the exact artifacts, upstream notices, source availability and any materials needed to rebuild or relink them.
