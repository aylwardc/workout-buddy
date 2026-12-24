"""Generate VLW data from locally installed Liberation Sans Regular and Bold."""
import struct, sys
from PIL import Image, ImageDraw, ImageFont

REG = '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'
BOLD = '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf'
# Printable ASCII, the accented letters of western European languages (Latin-1: é ñ ü ç ß à ö ...), curly
# quotes, dashes, the euro sign and "...". Any other letter (ł, œ, Greek ...) is drawn as its plain form
# (text_plain.h), never dropped. (Latin Extended-A as well would have added about 300 KB.)
EXTRA = '\u2018\u2019\u201a\u201c\u201d\u201e\u2013\u2014\u2022\u20ac\u2026'
TEXT = ''.join(chr(c) for c in range(32, 127)) + ''.join(chr(c) for c in range(0xA0, 0x100)) + EXTRA
DIGITS = ' 0123456789:-'                                     # the big time and the recording clock

FONTS = [  # (C name, file, pixel size, characters)
    ('R13', REG, 13, TEXT), ('R14', REG, 14, TEXT), ('R15', REG, 15, TEXT), ('R16', REG, 16, TEXT),
    ('B13', BOLD, 13, TEXT), ('B14', BOLD, 14, TEXT), ('B15', BOLD, 15, TEXT), ('B16', BOLD, 16, TEXT),
    ('B18', BOLD, 18, TEXT), ('B20', BOLD, 20, TEXT), ('B22', BOLD, 22, TEXT),
    ('B26', BOLD, 26, TEXT),   # Cards: short texts shown large
    ('B36', BOLD, 36, DIGITS), ('B40', BOLD, 40, DIGITS),
    ('B56', BOLD, 56, DIGITS),   # Lift: the reps after a set and the recording clock (2026-12-08)
]

def vlw(path, size, chars):
    f = ImageFont.truetype(path, size)
    glyphs, bitmaps = [], []
    for ch in sorted(set(chars)):   # sorted: M5GFX looks letters up by halving the list
        adv = int(round(f.getlength(ch)))
        x0, y0, x1, y1 = f.getbbox(ch, anchor='ls')
        w, h = max(0, x1 - x0), max(0, y1 - y0)
        if ch == ' ' or w == 0 or h == 0:
            w = h = 0
            bm = b''
            x0 = y0 = 0
        else:
            im = Image.new('L', (w, h), 0)
            ImageDraw.Draw(im).text((-x0, -y0), ch, font=f, fill=255, anchor='ls')
            bm = im.tobytes()
        glyphs.append((ord(ch), h, w, adv, -y0, x0))
        bitmaps.append(bm)
    asc = -f.getbbox('d', anchor='ls')[1]
    desc = f.getbbox('p', anchor='ls')[3]
    out = struct.pack('>6i', len(glyphs), 11, size, 0, asc, desc)
    for g in glyphs:
        out += struct.pack('>7i', *g, 0)
    for bm in bitmaps:
        out += bm
    return out

print('// fonts_data.h: made by tools/make_fonts.py from Liberation Sans (SIL Open Font License). Do not edit.')
print('#pragma once\n#include <stdint.h>')
total = 0
for name, path, size, chars in FONTS:
    data = vlw(path, size, chars)
    total += len(data)
    print(f'static const uint8_t VLW_{name}[{len(data)}] = {{')
    for i in range(0, len(data), 24):
        print('  ' + ','.join(str(b) for b in data[i:i + 24]) + ',')
    print('};')
print(f'// {total} bytes in all', file=sys.stderr)
