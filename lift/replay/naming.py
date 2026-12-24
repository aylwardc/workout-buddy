USB_END_IS_END_A = True
# end B dropped far (15 to 33 degrees) first at the put-down, never end A; the lifter always lowers the left end first, and that
# exercise's USB end is stated as right. So the USB end is end A. (python -m replay.ends RECS --putdown shows it.)


def other(side):
    return 'right' if side == 'left' else 'left'


def names(lab, o, bar_axis, switch='module'):
    """dict(a='left'|'right', b=...) for a page whose ends are named for the lifter's hands, or None (keep A and B).
    bar_axis: a function giving data.bar_axis's result (called only when the switch is on and a USB end is stated)."""
    sw = USB_END_IS_END_A if switch == 'module' else switch
    if sw is None:
        return None
    lab = lab or {}
    usb = lab.get('usb')
    if lab.get('stick_on') != 'bar' or usb not in ('left', 'right') or (o or {}).get('on_bar') != 'yes':
        return None
    if not (bar_axis() or {}).get('x_along'):
        return None
    a = usb if sw else other(usb)
    return dict(a=a, b=other(a))


# the page's words where they name the ends: {where: (the words as they are, the words with the ends named)}; {a} and
# {b} are 'left' / 'right'
WORDS = {
    'front.read': ('A and B are the two ends; which one is your left is not recorded.',
                   'L and R are the ends at your left and right hand, from where you said the stick\'s USB end points; '
                   'drawn as you see the bar from your own side, so your left hand\'s end is on the left of the '
                   'picture.'),
    'tl.read': ('(+ means end A is higher)', '(+ means the {a} end is higher)'),
    'notes.tilt': ('end A is the end the stick\'s own x axis points to; which end that is in the room is not recorded.',
                   'the left and right ends are the ends at your left and right hand, from where you said the stick\'s '
                   'USB end points.'),
}
# the page's script where it names the ends (the front view: its two letters, drawn so that the lifter's left hand's
# end is on the left of the picture, and the line under it)
JS = [
    ("const D=__DATA__;\n", "const D=__DATA__;\nconst EN=D.ends,FL=EN.a==='left'?-1:1;\n"),
    ("g.beginPath();g.moveTo(cx-L*Math.cos(a),Y(z)+L*Math.sin(a));g.lineTo(cx+L*Math.cos(a),Y(z)-L*Math.sin(a));g.stroke();",
     "g.beginPath();g.moveTo(cx-L*Math.cos(a),Y(z)+FL*L*Math.sin(a));g.lineTo(cx+L*Math.cos(a),Y(z)-FL*L*Math.sin(a));"
     "g.stroke();"),
    ("txt(g,'A',cx+L*Math.cos(a)+6,Y(z)-L*Math.sin(a)+4,'left',css('--ink'),12);"
     "txt(g,'B',cx-L*Math.cos(a)-6,Y(z)+L*Math.sin(a)+4,'right',css('--ink'),12);",
     "txt(g,EN.a[0].toUpperCase(),cx+FL*(L*Math.cos(a)+6),Y(z)-L*Math.sin(a)+4,FL>0?'left':'right',css('--ink'),12);"
     "txt(g,EN.b[0].toUpperCase(),cx-FL*(L*Math.cos(a)+6),Y(z)+L*Math.sin(a)+4,FL>0?'right':'left',css('--ink'),12);"),
    ("'end '+(cm>0?'A':'B')+' '", "'the '+(cm>0?EN.a:EN.b)+' end '"),
]


def words(where, text, en):
    """The text with the ends named (en from names()), or the text as it is (en None)."""
    if not en:
        return text
    old, new = WORDS[where]
    return text.replace(old, new.format(a=en['a'], b=en['b']))


def script(js, en):
    if not en:
        return js
    for old, new in JS:
        assert old in js, 'the page script changed: replay/naming.py JS needs the new words'
        js = js.replace(old, new, 1)
    return js

