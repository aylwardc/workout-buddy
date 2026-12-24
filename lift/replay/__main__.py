"""`.venv/bin/python -m replay make FILE --out DIR [--labels JSON] [--exercise NAME ...] [--try-cal]` (run in lift/):
one replay page; prints one line of JSON (ok, recording, bytes, seconds_to_make, reps, matched, or why). Exit code 0 when
a page was made, 1 when not."""
import json
import sys

from . import make


def main(argv):
    if not argv or argv[0] != 'make' or len(argv) < 2 or '--out' not in argv:
        print(__doc__)
        return 2
    path = argv[1]
    out = argv[argv.index('--out') + 1]
    labels = json.loads(argv[argv.index('--labels') + 1]) if '--labels' in argv else {}
    exercises = [argv[i + 1] for i, a in enumerate(argv) if a == '--exercise' and i + 1 < len(argv)]
    try:
        r = make(path, out, labels, exercises, '--try-cal' in argv)
    except Exception as e:  # noqa: BLE001 (one line, never a trace, for the caller's log)
        r = dict(ok=False, why='%s: %s' % (type(e).__name__, str(e)[:200]))
    print(json.dumps(r))
    return 0 if r.get('ok') else 1


sys.exit(main(sys.argv[1:]))
