#!/usr/bin/env python3


import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)
import numpy as np  # noqa: E402
import analyze  # noqa: E402

def result(r):
    """What the stick's copy must agree with: the counts, the trust phrase, and per lift its speeds."""
    reps = []
    for x in r['reps']:
        reps.append(dict(no=x['no'], partial=bool(x['partial']), mean=round(x['mean'], 6), peak=round(x['peak'], 6),
                         net=round(x['net'], 6), secs=round(x['seconds'], 5), speed_sure=bool(x['speed_sure']),
                         start=int(x['start']), end=int(x['end'])))
    full = r['full']
    out = dict(reps=len(full), partials=len(r['partials']), trust=r['set_trust'], fell=bool(r['fall']), lifts=reps,
               turns=len(r['turns']), window=round(r['window'], 4), g0=round(r['g0'], 6),
               pick_stop=int(r['pick_stop']) if r.get('pick_stop') is not None else -1,
               cal_used=bool(r.get('cal')),
               # v3.2: the runs (full reps per run, [] for one run), the set-up lifts left out, where the set started
               runs=[int(x) for x in (r.get('runs') or [])], setup=sum(1 for m in (r.get('setup') or []) if m['up']),
               on_floor=bool(r.get('on_floor', True)))
    if r.get('counted_by'):

        out.update(exercise=r.get('exercise'), counted_by=r['counted_by'], confidence=r.get('confidence'),
                   confidence_words=r.get('confidence_words'), v32_reps=r.get('v32_reps', len(full)),
                   profile=r.get('profile'))
    if full:
        ss = [x for x in full if x['speed_sure']] or full
        out.update(best=round(r['best']['mean'], 6), best_no=r['best']['no'], last=round(r['last']['mean'], 6),
                   last_no=r['last']['no'], loss=round(r['loss'], 6), mean=round(float(np.mean([x['mean'] for x in ss])), 6))
    return out


def run(path, cal=None, rules=None, exercise=None):
    h, rate, acc, gyr = analyze.read_bin(path)
    return result(analyze.analyze(h, rate, acc, gyr, rules, cal, exercise))


if __name__ == '__main__':
    if '--one' in sys.argv:   # one file, as stick.py lift analyze shows it beside the stick's answer

        # profile for it counts the set; --no-profile gives v3.2 alone, as before)
        path = sys.argv[sys.argv.index('--one') + 1]
        ex = None
        if '--exercise' in sys.argv:
            ex = sys.argv[sys.argv.index('--exercise') + 1] or None
        elif '--no-profile' not in sys.argv:
            import learn
            ex = learn.file_label(path) or None
        print(json.dumps(run(path, None, None, ex)))
        sys.exit(0)
    raise SystemExit('expected --one FILE')
