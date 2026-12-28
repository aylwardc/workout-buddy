"""Account-local descriptions for coach reads. No writes or selection of alternative measurements."""
from collections import Counter
from datetime import datetime
import math
import re

import coach_history
import history
import sheet


def _number(value):
    try:
        f = float(value) if not isinstance(value, bool) else None
    except (TypeError, ValueError, OverflowError):
        return None
    if f is not None and math.isfinite(f):
        return int(f) if f.is_integer() else f
    return None


def unique_sets(rows):
    """A recording ID must identify exactly one set before joining any rep rows."""
    counts = Counter(str(row.get('Recording') or '') for row in rows)
    duplicates = {key for key,n in counts.items() if key and n > 1}
    return [row for row in rows if str(row.get('Recording') or '') not in duplicates], duplicates


def warn_duplicates(sync, gaps, duplicates):
    if duplicates:
        sync.pop('latest_visible', None)
        sync['warning'] = 'Repeated recording IDs. Affected sets and recording gaps are omitted.'
        gaps.clear()


def sync_state(sticks, server, now):
    """Zero pending is only an observation. A delayed last set may be invisible."""
    if server:
        return 'pending'
    active = [s for s in sticks or [] if not s.get('ended')]
    if len(active) != 1:
        return 'unknown'
    status = active[0].get('sync') or {}
    at, n = status.get('at'), status.get('pending_sets')
    if type(at) is not int or not 0 <= now - at <= 150 or type(n) is not int or n < 0:
        return 'unknown'
    return 'pending' if n else 'no pending reported'


def order(row, times):
    rec = str(row.get('Recording') or '')
    start = times.get(rec, {}).get('start')
    return (history.set_day(row) or datetime.min.date(),
            datetime.fromisoformat(start).timestamp() if start else float('-inf'),
            str(row.get('Time') or '').zfill(5), rec)


def timeline(rows, times, state, now):
    """Rows include every visible exercise on the days in scope, before truncation."""
    ordered = sorted(rows, key=lambda row: order(row, times))
    ids = [str(r.get('Recording') or '') for r in ordered]
    occurrences = Counter(ids)
    by_day, problems = {}, set()
    for row, rec in zip(ordered, ids):
        day = history.set_day(row)
        item = times.get(rec, {})
        if not day or not item.get('start') or not item.get('end') or occurrences[rec] > 1:
            problems.add(day)
            continue
        start, end = (datetime.fromisoformat(item[k]) for k in ('start', 'end'))
        prior = by_day.setdefault(day, [])
        if (day != start.date() or start >= end or end.timestamp() > now or
                (prior and prior[-1][2] > start)):
            problems.add(day)
        prior.append((rec, start, end))
    gaps = {}
    for day, entries in by_day.items():
        if day in problems:
            continue
        for (previous, _, end), (rec, start, _) in zip(entries, entries[1:]):
            numbers = [re.fullmatch(r'(\d{3,5})-\d{8}-\d{4}(?:-[b-h])?', name) for name in (previous, rec)]
            if not all(numbers) or start.date() != end.date():
                continue
            if int(numbers[1][1]) != 1 + int(numbers[0][1]):
                gaps[rec] = 'possible missing set'
            elif state == 'no pending reported':
                gaps[rec] = round(start.timestamp() - end.timestamp())
    sync = dict(state=state, rest_verified=False)
    if ordered:
        day = history.set_day(ordered[-1])
        if day in problems or None in problems:
            sync['warning'] = 'Check the recording times and identities before choosing the latest set.'
        else:
            sync['latest_visible'] = ids[-1]
            if gaps.get(ids[-1]) == 'possible missing set':
                sync['warning'] = 'A recording may be missing before this set.'
    sync['next_check'] = ('Confirm the intended recording. For a live decision recheck get_sets after setup_status. '
                          'If the list or count changed, refresh before advising. Never repeat a set to test sync.')
    return ordered, gaps, sync


def add_gap(target, gaps, rec, compact=False):
    # Keep the legacy shape readable but never give a recording interval as measured rest.
    if compact:
        target.pop('rest', None)
    else:
        target['Rest before (s)'] = ''
    gap = gaps.get(rec)
    if type(gap) is int:
        target['gap_s' if compact else 'Recording gap (s)'] = gap
    elif gap:
        target['sync_warning' if compact else 'Sync warning'] = gap


def _bounds(row, reps, n, loss):
    """Plausible slowdown ranges from the two-decimal speed cells, not sensor accuracy."""
    if not n or len(reps) != n:
        return None
    speeds = []
    for i, rep in enumerate(reps, 1):
        speed = _number(rep.get('Mean speed (m/s)'))
        note = str(rep.get('Note') or '').lower()
        if (_number(rep.get('Rep')) != i or speed is None or speed <= .005 or
                'partial' in note or 'doubtful' in note or rep.get('Side')):
            return None
        speeds.append(speed)
    best = max(speeds)
    if best != _number(row.get('Best speed (m/s)')) or speeds[-1] != _number(row.get('Last speed (m/s)')):
        return None
    # Keep the raw summary check above. Match history.rep_speeds for display and rounding bounds.
    speeds = [float('%.2f' % s) for s in speeds]
    best = max(speeds)
    bounds = [(max(0, 100 * (1 - (s + .005) / (best - .005))),
               100 * (1 - (s - .005) / (best + .005))) for s in speeds]
    if speeds.count(best) == 1:
        # The reference and this rep are the very same observation.
        bounds[speeds.index(best)] = (0, 0)
    lo, hi = bounds[-1]
    return (bounds, speeds) if lo - .5 <= loss <= hi + .5 else None


def exercise_conflict(row, reps):
    """A correction may have reached Sets before all the matching Reps."""
    key = sheet.ex_key(str(row.get('Exercise') or ''))
    return any(str(r.get('Exercise') or '').strip() and sheet.ex_key(str(r['Exercise'])) != key for r in reps)


def combined_runs(row):
    """Runs reported for one recording without corresponding separate measured sides."""
    total, runs = sheet.parse_reps(row.get('Actual reps'))
    if (runs and len(runs) > 1 and total == _number(row.get('Reps')) and
            sheet.count_source(row.get('Counted by')) == 'said' and not sheet.row_sides(row)):
        return runs
    return None


def stale_split(row):
    """A combined recording can retain the old split after a same-total edit."""
    words = sheet._bare_counted(row.get('Counted by'))
    return (bool(coach_history.split_caption(words, sheet)) and
            not sheet.row_sides(row) and not combined_runs(row))


def describe(row, reps, pending=False):
    """Use only this recording's facts and the same read of Sets and Reps."""
    n = _number(row.get('Reps'))
    result = dict(count_source=row.get('Count source'), speed_use='withheld')
    if type(n) is int and (n > 0 or (n == 0 and result['count_source'] == 'the user said it')):
        result['reps'] = n
    setup = row.get('Setup') or {}
    move = (row.get('Movement') or {}).get('movement') or {}
    note = sheet.split_note(str(row.get('Note') or ''))[0].lower()
    loss = _number(row.get('Slowed (%)'))
    first = row.get('Rep order')
    expected = {'raise': 'concentric first', 'lower': 'eccentric first'}.get(move.get('first'))
    stated = setup.get('starts_with')
    if pending:
        reason = 'correction or upload pending'
    elif result.get('reps') == 0:
        reason = 'zero working reps reported'
    elif combined_runs(row):
        result['reported_runs'] = combined_runs(row)
        reason = 'reported runs without separate measurements'
    elif stale_split(row):
        reason = coach_history.CONFLICT
        result['block_issue'] = reason
    elif exercise_conflict(row, reps):
        reason = 'rep exercise differs from set'
    elif 'reps' not in result or row.get('Worth asking how many') or sheet.unclear(row):
        reason = 'working count uncertain'
    elif sheet.row_sides(row) or move.get('sides') in ('blocks', 'alternating', 'one_side') or any(r.get('Side') for r in reps):
        reason = 'separate sides'
    elif setup.get('uncertain') or not setup.get('stick_on') or setup.get('concentric_is') != 'up':
        reason = 'upward effort unverified'
    elif (expected and expected != first) or (first and stated and first != stated + ' first'):
        reason = 'working direction absent or conflicting'
    elif first == 'eccentric first' and str(row.get('Eccentric times (s)') or '').startswith('-'):
        reason = 'first lowering time missing'
    elif any(flag in note for flag in ('turned on bar', 'moved or fell', 'speed doubtful',
                                        'speeds doubtful', 'speeds are doubtful')):
        reason = 'movement or speed warning'
    elif loss is None or not 0 <= loss <= 100:
        reason = 'no reliable slowdown'
    else:
        measurements = _bounds(row, reps, n, loss)
        if measurements:
            bounds, speeds = measurements
            best = max(speeds)
            result.update(speed_use='descriptive only', final_loss_pct=loss,
                          displayed_speed_m_s=dict(first=speeds[0], last=speeds[-1], fastest=best,
                                                   fastest_reps=[i for i, s in enumerate(speeds, 1) if s == best]))
            limit, past = _number(row.get('Limit (%)')), _number(row.get('Past limit at rep'))
            if not limit or not 0 < limit <= 100:
                return result
            result['mark_pct'] = limit
            if type(past) is int and 1 <= past <= n:
                result['reported_first_crossing_rep'] = past
                lo, hi = bounds[past-1]
                if hi <= limit + 1e-9 or any(a > limit + 1e-9 for a, b in bounds[:past-1]):
                    result['caution'] = 'crossing inconsistent with displayed speeds'
                elif lo <= limit + 1e-9 or (loss < limit and bounds[-1][1] >= limit - 1e-9):
                    result['caution'] = 'rounding near mark'
            else:
                if past is not None or any(lo > limit + 1e-9 for lo, hi in bounds):
                    result['caution'] = 'crossing inconsistent with displayed speeds'
                elif any(hi > limit + 1e-9 for lo, hi in bounds):
                    result['caution'] = 'rounding near mark'
            return result
        reason = 'missing or inconsistent rep measurements'
    result['reason'] = reason
    return result


def corrections(rows, labels):
    """Return pending counts from this account, without writing either source.

    A direct answer can reach local storage before the sheet. If both contain
    answers and disagree, no timestamp order is guaranteed.
    """
    changes = {}
    for r in rows:
        rec = r.get('Recording')
        actual = r.get('Actual reps')
        actual = '' if actual is None else str(actual).strip()
        label = labels.get(rec) or {}
        linked = (rec and label.get('exercise') and sheet.ex_key(label['exercise']) == sheet.ex_key(r.get('Exercise')))
        local = sheet.runs_text(label) if linked else None
        direct = label.get('source') in ('on the Today page', 'on the stick', 'coach', 'the coach (correct_set)')
        has_local = local is not None and local != ''
        if not actual and not (has_local and direct):
            continue
        n, runs = sheet.parse_reps(actual or local)
        if n is None:
            changes[rec] = None
            continue
        sides = sheet.row_sides(r)
        if sides and len(runs) == 1:
            runs = [n, n]
            n *= 2
        if actual and has_local and sheet.parse_reps(local) != (n, runs):
            changes[rec] = None
        # Repeating an already stated count can still leave a newer write in flight.
        elif ((linked and label.get('pending_sheet')) or not actual or
              sheet.count_source(r.get('Counted by')) != 'said' or
              n != _number(r.get('Reps')) or
              (len(runs) > 1 and runs != sides and not (has_local and combined_runs(r) == runs))):
            changes[rec] = n
    return changes


def corrected(row, changes):
    """Overlay only the coach response. Keep an unresolved count blank."""
    rec = row.get('Recording')
    if rec in changes:
        n = changes[rec]
        row['Reps'] = n if n is not None else ''
        row['Count source'] = 'the user said it' if n is not None else 'no count yet'
        row['Counted by'] = 'pending correction' if n is not None else 'check conflicting answers'
        row['Worth asking how many'] = n is None
    elif not (combined_runs(row) or stale_split(row) or
              (row.get('Count source') == 'the user said it' and _number(row.get('Reps')) == 0)):
        return
    # Even after the set row updates, old rep rows may still be present.
    for key in ('Best speed (m/s)', 'Last speed (m/s)', 'Slowed (%)', 'Past limit at rep',
                'Rep speeds (m/s)', 'Eccentric times (s)'):
        row[key] = ''
