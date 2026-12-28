"""Read-only compact history for the current account. Never enqueue learning or edits."""
from collections import Counter
from datetime import datetime
import math
import re

MOVEMENT = ('before','first','sides','after','origin')
NAME = 'get_set_context'
TOOL = dict(name=NAME, title='Read one set and earlier observations',
            description='Exact recording ID among the latest 300 visible sets in the window. Earlier sets share exercise, recorded load and rep total. '
            'Check source, placement, actual variation and role separately. Unknown fields are not matches. '
            'Descriptive speeds do not verify working boundaries. Gaps do not establish rest.',
            inputSchema={'type':'object','properties':{
                'recording':{'type':'string','minLength':1,'maxLength':80},
                'explain_recording':{'type':'string','minLength':1,'maxLength':80,
                    'description':'One other exact ID. First selection reason in this snapshot only. No match gives no information about existence.'},
                'days':{'type':'integer','minimum':1,'maximum':365,'default':90},
                'limit':{'type':'integer','minimum':1,'maximum':5,'default':3}},
                'additionalProperties':False,'required':['recording']},
            annotations={'readOnlyHint':True,'openWorldHint':False})


def number(x):
    try:
        v=float(x)
        if not isinstance(x,bool) and math.isfinite(v) and v>=0:
            return v
    except (TypeError,ValueError,OverflowError):
        pass


def instant(x):
    try:
        dt=datetime.fromisoformat(x)
        if dt.utcoffset() is not None:
            return dt.timestamp()
    except (TypeError,ValueError,OverflowError):
        pass


def planned_role(row, day, exact_item, file_label=None):
    # Use the stick's original slot and only versions already delivered before the set.
    start=instant(row.get('Start'))
    rec=row.get('Recording')
    kept=(day.get('sets') or {}).get(rec) or {}
    if start is None or not rec or (kept.get('row') or {}).get('Recording')!=rec:
        return 'unknown'
    # Older snapshots omitted the plan label. Never replace a conflicting saved label.
    label=kept.get('plan_label')
    if label is None and file_label is not None:
        label=file_label(rec)
    if not label or not label.get('from_plan') or not {'sets','weight','reps'}<=label.keys():
        return 'unknown'
    roles=set()
    for version in day.get('plans') or []:
        when=version.get('given_at')
        if version.get('via')!='the stick' or type(when) is not int or not 0<when<start:
            continue
        item=exact_item(version.get('items') or [],version.get('id'),label,row.get('Exercise'))
        if item:
            if type(item.get('warm')) is not bool:
                return 'unknown'
            roles.add('warm-up' if item['warm'] else 'work')
    return roles.pop() if len(roles)==1 else 'unknown'


def annotate(snapshot,worker):
    today=worker.HIST.TD
    by_day={}
    for row in snapshot['sets']:
        # Sheet columns with these names cannot supply trusted annotations.
        row['role']='unknown'
        row.pop('recorded_blocks',None)
        rec=row.get('Recording') or ''
        if not worker.sheet.REC_RE.fullmatch(rec):
            continue
        day=today._rec_day(rec)
        if day and day==str(worker.set_day(row)):
            if day not in by_day:
                by_day[day]=today._day(day)
            row['role']=planned_role(row,by_day[day],today._exact_item,today.file_label)
        blocks=worker.sheet.row_sides(row)
        if blocks:
            row['recorded_blocks']=blocks


def valid_runs(values, count):
    return (isinstance(values,list) and len(values)>1 and all(type(n) is int and n>=0 for n in values)
            and sum(values)==count)


PENDING = 'correction or upload pending'
UNVERIFIED = 'block structure unverified'
CONFLICT = 'conflicting block details'


def split_caption(words, sheet):
    """Recognize the writer's split wording. A caption alone cannot establish blocks."""
    return re.match(re.escape(sheet.YOU_SAID) + r' +(\d+(?: *\+ *\d+)+)\b', words)


def check_blocks(row, reps, sheet):
    """Use the same sorted, live reps as describe(). Never derive blocks from Side."""
    card = row['Coach evidence']
    if card.get('reason') == PENDING:
        return
    recorded = sheet.row_sides(row)
    reported = card.get('reported_runs')
    # A delayed same-total edit can leave the previous "you said 2+2" on the row.
    # Counted by alone cannot supply a reported answer.
    words = sheet._bare_counted(row.get('Counted by'))
    match = split_caption(words, sheet)
    if match:
        runs = sheet.parse_reps(match[1])[1]
        if not runs or runs != (recorded or reported):
            card['block_issue'] = CONFLICT
    # The writer can render an unequal plan as "the plan: 3+1", which
    # row_sides cannot verify. Never infer blocks from free text or treat
    # an unresolved side marker as evidence of continuous repetitions.
    side_hint = sheet.SIDES_WORDS in words or re.search(r'\ba side\b', words)
    other_split = not match and re.search(r'\d *\+ *\d', words)
    if not recorded and (side_hint or other_split):
        card.setdefault('block_issue', UNVERIFIED)
    if not any(r.get('Side') for r in reps):
        return
    if not recorded:
        card['block_issue'] = CONFLICT if reported else UNVERIFIED
        return
    # Only validate a saved split. Even equal side totals can mask a reordered
    # or duplicate rep. A missing side cell within tagged reps is ambiguous.
    if not valid_runs(recorded, len(reps)):
        card['block_issue'] = CONFLICT
        return
    expected = (j for j, n in enumerate(recorded, 1) for _ in range(n))
    for i, (rep, side) in enumerate(zip(reps, expected), 1):
        if number(rep.get('Rep')) != i or number(rep.get('Side')) != side:
            card['block_issue'] = CONFLICT
            return


def block_issue(raw, blocks, movement, edit):
    if edit == 'check conflicting answers':
        return edit
    if edit or raw.get('reason') == PENDING:
        return PENDING
    if raw.get('block_issue'):
        return raw['block_issue']
    runs = raw.get('reported_runs')
    if runs is not None and (not valid_runs(runs, raw.get('reps')) or blocks is not None
                             or raw.get('count_source') != 'the user said it'):
        return CONFLICT
    if blocks is not None and not valid_runs(blocks, raw.get('reps')):
        return CONFLICT
    if not blocks and not runs and (raw.get('reason') == 'separate sides'
            or movement.get('sides') in ('blocks', 'alternating', 'one_side')):
        return UNVERIFIED


def compact(row):
    raw=row.get('Coach evidence') or {}
    setup=row.get('Setup') or {}
    movement=(row.get('Movement') or {}).get('movement') or {}
    count=raw.get('reps')
    source=raw.get('count_source')
    out=dict(recording=row['Recording'], start=row.get('Start'), exercise=row.get('Exercise'),
             weight_lb=number(row.get('Weight (lb)')), reps=count, count_source=source,
             planned_reps=number(row.get('Planned reps')), actual_variation=row.get('Actual variation') or None,
             planned_variation=row.get('Planned variation') or None, role=row.get('role') or 'unknown',
             placement=None if setup.get('uncertain') else setup.get('stick_on'), machine=setup.get('machine'),
             effort=setup.get('concentric_is'), order=row.get('Rep order') or None,
             movement={k:movement[k] for k in MOVEMENT
                       if movement.get(k) not in (None,'','unknown') and movement.get('source')=='confirmed'},
             speed_use='withheld', gap_s=number(row.get('Recording gap (s)')))
    if row.get('Sync warning'):
        out['sync_warning']=row['Sync warning']
    if row.get('Counted by') in ('pending correction','check conflicting answers'):
        out['edit']=row['Counted by']
    blocks=row.get('recorded_blocks')
    issue=block_issue(raw, blocks, out['movement'], out.get('edit'))
    if issue:
        out['comparison_unavailable']=issue
    if type(count) is not int or count!=number(row.get('Reps')) or not source or source!=row.get('Count source'):
        out.update(reps=None,count_source=None,reason='count unavailable or inconsistent')
    elif raw.get('speed_use')!='descriptive only' or issue or not out['placement'] or out['effort']!='up':
        out['reason']=raw.get('reason') or issue or 'measurement unavailable'
        runs=raw.get('reported_runs')
        if issue != PENDING:
            if valid_runs(runs,count) and source=='the user said it':
                out['reported_runs']=runs
            if valid_runs(blocks,count):
                out['recorded_blocks']=blocks
    else:
        out.update({k:raw[k] for k in ('speed_use','displayed_speed_m_s','final_loss_pct',
                    'mark_pct','reported_first_crossing_rep','caution') if k in raw})
    return out


def check_headers(sheet, name, headers):
    """Check before dict(zip(...)) can silently replace a measurement."""
    known = set(sheet.TABLES[name]['headers'])
    known.update(sheet.RENAMED.get(name, {}).values())
    if any(n > 1 and h in known for h, n in Counter(headers).items()):
        raise ValueError(f'Duplicate {name} column. Check the sheet headers before comparing sets.')


def validate(recording, limit):
    if type(limit) is not int or not 1<=limit<=5 or not isinstance(recording,str) or not 1<=len(recording)<=80:
        raise ValueError('Give one recording and a limit from 1 to 5.')


def ordering_issue(target, start, end):
    if target is None:
        return 'unknown target start'
    if start is None or end is None:
        return 'unknown candidate start or end'
    if start >= end:
        return 'invalid interval'
    if start == target:
        return 'equal starts'
    if start > target:
        return 'later start'
    if end > target:
        return 'overlaps target start'


def prior_facts(prior):
    # Never repeat sheet text, identifiers, speeds or arrays of arbitrary length.
    facts = {k: prior[k] for k in ('reps','count_source','weight_lb','edit','comparison_unavailable')
             if k in prior}
    blocks = [key for key in ('reported_runs','recorded_blocks') if key in prior]
    if blocks:
        facts['block_fields'] = blocks
    return facts


def context(snapshot, recording, limit=3, *, explain=None):
    validate(recording, limit)
    rows=snapshot['sets']
    ids=Counter(r.get('Recording') for r in rows)
    if ids[recording]!=1:
        raise ValueError('Recording missing or ambiguous in this account and period.')
    row=next(r for r in rows if r.get('Recording')==recording)
    selected=compact(row)
    earlier=[]
    skipped=Counter()
    target=instant(selected['start'])
    explanation = {'status':'no match'}
    candidate = None

    def omit(reason, prior, **detail):
        skipped[reason] += 1
        if focused:
            explanation.update(status='omitted', reason=reason, candidate=prior_facts(prior), **detail)

    for r in rows:
        if r is row or not selected['exercise'] or r.get('Exercise')!=selected['exercise']:
            continue
        if not r.get('Recording') or ids[r['Recording']]!=1:
            skipped['identity']+=1
            continue
        focused = explain is not None and explain(r)
        end=instant(r.get('End'))
        start=instant(r.get('Start'))
        timing = ordering_issue(target, start, end)
        if timing:
            omit('not demonstrably earlier', compact(r) if focused else None, timing=timing)
            continue
        prior=compact(r)
        fields = []
        if not selected['reps'] or prior['reps'] != selected['reps']:
            fields.append('reps')
        if selected['weight_lb'] is None or prior['weight_lb'] != selected['weight_lb']:
            fields.append('weight_lb')
        if fields:
            omit('different or absent load or reps', prior, fields=fields)
            continue
        if selected.get('comparison_unavailable'):
            omit('target ' + selected['comparison_unavailable'], prior)
            continue
        if prior.get('comparison_unavailable'):
            omit('prior ' + prior['comparison_unavailable'], prior)
            continue
        fields = [k for k in ('reported_runs','recorded_blocks') if prior.get(k)!=selected.get(k)]
        if fields:
            omit('different or absent reported blocks', prior, fields=fields)
            continue
        left,right=selected['movement'],prior['movement']
        fields = ['movement.'+k for k in MOVEMENT if k in left and k in right and left[k]!=right[k]]
        fields.extend(k for k in ('actual_variation','planned_variation','placement','machine','order','effort')
                      if prior[k] and selected[k] and prior[k]!=selected[k])
        warm = [side for side,v in (('target',selected),('prior',prior)) if v['role']=='warm-up']
        if fields or warm:
            omit('different recorded context or warm-up', prior, fields=fields, planned_warm_up=warm)
            continue
        unknown=[k for k in ('actual_variation','placement','order','effort')
                 if not selected[k] or not prior[k]]
        if not all(k in left and k in right for k in MOVEMENT):
            unknown.append('movement')
        if 'unknown' in (selected['role'],prior['role']):
            unknown.append('role')
        if any(v['placement'] in ('weight stack','handle','moving part') and not v['machine'] for v in (selected,prior)):
            unknown.append('machine')
        prior['unverified_fields']=unknown
        if focused:
            candidate = prior
        earlier.append((start, prior))
    earlier.sort(key=lambda pair:(pair[0],pair[1]['recording']),reverse=True)
    if candidate is not None:
        position = next(i for i, (_, v) in enumerate(earlier, 1) if v is candidate)
        if position <= limit:
            explanation.update(status='included', position=position)
        else:
            explanation.update(status='omitted', reason='beyond_limit', position=position,
                               candidate=prior_facts(candidate), unverified_fields=candidate['unverified_fields'])
    result = dict(selected=selected, earlier_same_load_and_reps=[v for _,v in earlier[:limit]],
                omitted=dict(skipped, beyond_limit=max(0,len(earlier)-limit)), rest_verified=False,
                scope='Current account snapshot. Earlier recordings may include subsequent corrections.',
                sync={k:v for k,v in snapshot.get('sync',{}).items()
                      if k in ('state','warning','review_pending','latest_visible')},
                **{k:snapshot[k] for k in ('days','from','to','left_out_older','recording_conflicts','undated_rows') if k in snapshot})
    if explain is not None:
        result['explanation'] = explanation
    return result


def same_exercise(rows, recording):
    # Only after duplicate checks, the full timeline and the 300-row cutoff.
    exercise = next((r.get('Exercise') for r in rows if r.get('Recording') == recording), None)
    return [r for r in rows if r.get('Exercise') == exercise]


def read(worker, args, mode):
    explain = args.get('explain_recording')
    if 'explain_recording' in args and (type(explain) is not str or not 1 <= len(explain) <= 80):
        raise ValueError('Give one exact ID for explain_recording.')
    if set(args)-{'recording', 'limit', 'days', 'explain_recording'}:
        raise ValueError('Expected a recording, optional days and limit.')
    recording, days, limit = args.get('recording'), args.get('days', 90), args.get('limit', 3)
    if type(days) is not int or not 1 <= days <= 365:
        raise ValueError('days must be a whole number from 1 to 365.')
    validate(recording, limit)

    def render(tabs=None):
        data, _ = worker.t_get_sets(dict(days=days), notify=False, tabs=tabs,
                                    context_id=recording if tabs is not None else None)
        annotate(data, worker)

        def matches(row):
            if row['Recording'] != explain or not worker.sheet.REC_RE.fullmatch(explain):
                return False
            # The service enforces the lower date bound but can retain future dates.
            day = worker.set_day(row)
            return day is not None and data['from'] <= day.isoformat() <= data['to']

        return context(data, recording, limit, explain=matches if explain is not None else None)

    if mode == 'reference':
        return render()
    import context_reader
    if mode != 'projected':
        raise ValueError('Unknown context reader.')
    return context_reader.fetch(render)


def install(worker, mode='projected'):
    if mode != 'reference':
        import context_reader
        context_reader.register()

    def call(args):
        try:
            result = read(worker, args, mode)
            return result, 1 + len(result['earlier_same_load_and_reps'])
        except ValueError as exc:
            raise worker.Refused(str(exc)) from None

    worker.TOOLS.append(TOOL)
    worker.TOOL_NAMES.add(NAME)
    worker.IMPL[NAME] = call
