#!/usr/bin/env python3
'Coach jobs for the authenticated connector. Commands are tools and call.'


import datetime
import fcntl
import json
import os
import re
import secrets
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sheet  # noqa: E402
import guide as G  # noqa: E402
import coach_evidence as evidence
import history as HIST  # noqa: E402  (H is the request handler below)
import notes as NOTES  # noqa: E402

DIR = os.environ.get('COACH_DIR', os.path.join(HERE, 'coach'))
DOOR_DIR = os.environ.get('DOOR_DIR', os.path.join(HERE, 'door'))
LIFT_DIR = os.environ.get('LIFT_DIR', sheet.LIFT)

MAX_BODY = 384 * 1024           # signed MCP, including escaped notes and variations on all 64 rows
WRONG_PER_MIN = int(os.environ.get('COACH_WRONG_PER_MIN', '20'))   # wrong addresses from one address a minute before 429
WRONG_LOG_PER_MIN = 30          # refusal lines a minute in the log, at most
CALLS_PER_MIN = int(os.environ.get('COACH_CALLS_PER_MIN', '30'))   # tool calls a minute (each one is 1 to 4 calls to the sheet's script)
CALLS_PER_DAY = 1500
AT_ONCE = 4                     # tool calls worked on at the same time
PROFILE_MAX = sheet.PROFILE_MAX  # letters in one section of the profile (About me, Goals, Program notes)
NOTE_MAX = 300                  # letters in a note on a plan row or a set
SUPPORTED = ['2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05']
VERSION = '1.35'


def _private_dir():
    os.makedirs(DIR, mode=0o700, exist_ok=True)


def log(text):
    _private_dir()
    p = os.path.join(DIR, 'coach.log')
    try:
        if os.path.getsize(p) > 512 * 1024:
            os.replace(p, p + '.1')
    except OSError:
        pass
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, 'a') as f:
        f.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), text))


COUNT_LOCK = threading.Lock()


def count(**kw):
    """Today's counts in coach/counts.json: {"day", "calls", "tools": {name: n}, "refused": {why: n}, "last_call"}."""
    with COUNT_LOCK:
        _private_dir()
        p = os.path.join(DIR, 'counts.json')
        try:
            with open(p) as f:
                c = json.load(f)
        except (OSError, ValueError):
            c = {}
        day = time.strftime('%Y-%m-%d')
        if c.get('day') != day:
            c = {'day': day, 'calls': 0, 'tools': {}, 'refused': {}}
        if 'tool' in kw:
            c['calls'] += 1
            c['tools'][kw['tool']] = c['tools'].get(kw['tool'], 0) + 1
            c['last_call'] = int(time.time())
        if 'refused' in kw:
            c['refused'][kw['refused']] = c['refused'].get(kw['refused'], 0) + 1
        tmp = p + '.tmp'
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump(c, f)
        os.replace(tmp, p)
        return c


class Window:
    """Counts per key within the current minute (and day)."""
    def __init__(self):
        self.lock = threading.Lock()
        self.minute = None
        self.n = {}

    def add(self, key):
        with self.lock:
            m = int(time.time() // 60)
            if m != self.minute:
                self.minute, self.n = m, {}
            self.n[key] = self.n.get(key, 0) + 1
            return self.n[key]


WRONG = Window()          # wrong addresses, per client address
WRONG_LOG = Window()      # refusal lines written
CALLS = Window()          # tool calls (all clients together)
BUSY = threading.BoundedSemaphore(AT_ONCE)


# ------------------------------------------------------------------ small helpers for the tools
def local(t):
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(t)) if t else None


def ago(t):
    if not t:
        return None
    s = max(0, int(time.time() - t))
    if s < 120:
        return '%d seconds ago' % s
    if s < 7200:
        return '%d minutes ago' % (s // 60)
    if s < 172800:
        return '%.1f hours ago' % (s / 3600)
    return '%d days ago' % (s // 86400)


def when(t):
    return {'at': local(t), 'ago': ago(t)} if t else None


class Refused(Exception):
    """Bad input from the AI: said back in words it can act on (a tool result marked as an error)."""


set_day = HIST.set_day


def find_recording(rows, rec):
    """The full recording name for `rec` (the name as get_sets gives it, or just its number, "001")."""
    rec = str(rec or '').strip()
    if not rec:
        raise Refused('Give the recording id from get_sets (the "Recording" column, for example "001-20261223-1000").')
    names = []
    for r in rows:
        n = str(r.get('Recording', ''))
        if n and n not in names:
            names.append(n)
    if rec in names:
        return rec
    hits = [n for n in names if n.startswith(rec + '-') or n.split('-')[0].lstrip('0') == rec.lstrip('0')]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        raise Refused('"%s" matches several recordings (%s); give the full id.' % (rec, ', '.join(hits[:5])))
    return None


def check_name(name):
    n = sheet._ascii(str(name))
    if not n:
        raise Refused('The exercise name is empty.')
    if len(n) > sheet.NAME_MAX:
        raise Refused('The exercise name "%s" is longer than %d letters (the stick shows it on a small screen): '
                      'shorten it, for example "Romanian deadlift".' % (n, sheet.NAME_MAX))
    if not all(32 <= ord(c) < 127 for c in n):
        raise Refused('The exercise name "%s" has letters the stick cannot show: use plain English letters.' % n)
    return n


def check_weight(w, what='weight'):
    if isinstance(w, bool) or not isinstance(w, (int, float)):
        raise Refused('The %s must be a number of pounds (lb), 0 to 1000.' % what)
    if not 0 <= w <= 1000:
        raise Refused('The %s %s lb is not 0 to 1000.' % (what, w))
    return int(w) if float(w).is_integer() else round(float(w), 1)


def check_note(n, most=None, what='A note'):
    most = most or NOTE_MAX
    if not isinstance(n, str):
        raise Refused('%s must be text.' % what)
    n = re.sub(r'\s+', ' ', n).strip()
    if len(n) > most:
        raise Refused('%s is at most %d letters (this one has %d).' % (what, most, len(n)))
    return n


def sheet_rows_or_none(table, deleted_too=False, *, context=False):


    try:
        if context:
            headers, cells = sheet._need().read(table)
            coach_history.check_headers(sheet, table, headers)
            rows = [dict(zip(headers, row)) for row in cells]
        else:
            rows = sheet.read_table(table)
    except sheet.SheetError as e:
        if 'no such tab' in str(e):
            return []
        raise
    return sheet.live(rows) if table in ('Sets', 'Reps') and not deleted_too else rows


def deleted_refusal(name):
    """A Refused for a recording that was deleted, or None."""
    name = str(name or '').strip()
    gone = sheet.deleted_sets()
    hit = [r for r in gone if r == name or r.startswith(name + '-') or r.split('-')[0].lstrip('0') == name.lstrip('0')]
    if len(hit) == 1:
        return Refused('Set %s was deleted (%s): it is not in the log. If the user wants it back, restore_set("%s").'
                       % (hit[0], gone[hit[0]].get('by', ''), hit[0]))
    return None


# the road a call of the stick's came by, as sheet.note_stick records it ("via"): at home, through the door when away, or

ROADS = {'home': 'home Wi-Fi', 'door': 'the door (away)', 'public': 'the service\'s public address'}


def plan_fetch_info():
    f = sheet.stick_fetches().get('plan')
    if not f:
        return {'stick_last_fetched_plan': None,
                'stick_fetch_note': 'the home server has no record of the stick asking for a plan yet'}
    return {'stick_last_fetched_plan': dict(when(f['at']), road=ROADS.get(f.get('via'), 'the door (away)'))}


PLAN_WHEN = ('The stick asks the home server for the plan when the Lift app is opened, when it wakes on a network, '
             'every minute while Lift waits for a set (for 20 minutes after the last press or set, then every 5 '
             'minutes), right after a set has been sent, and at once when the user holds Front on Lift\'s Ready screen; '
             'the home server\'s copy is fresh now, so the stick has it at its next ask.')


def stick_item(it):
    out = {'exercise': it['exercise'], 'weight_lb': it.get('weight'), 'sets': it['sets'], 'reps': it.get('reps'),
           'limit_pct': ('Off' if it.get('limit') == 0 else it.get('limit'))}
    if it.get('limit') is None:
        out['limit_pct'] = "the stick's own Limit setting"
    return out


# ------------------------------------------------------------------ the tools


# rules of a call) stays in this file.
def _zone():
    """The home server's time zone as the machine names it ("America/Los_Angeles"), never written into the code."""
    z = os.environ.get('TZ', '').lstrip(':')
    if z and not z.startswith('/'):
        return z
    try:
        p = os.path.realpath(z or '/etc/localtime')
        if 'zoneinfo/' in p:
            return p.split('zoneinfo/', 1)[1]
    except OSError:
        pass
    return time.strftime('%Z') or 'unknown'


ZONE = _zone()
TZ_WORDS = ' (the home server\'s time zone, %s)' % ZONE


def W(text):
    return G.fill(text, who='the user', whose='the user\'s', you='you', tz=TZ_WORDS,
                  program_tools=' (get_program, set_program)', plan_tools=' (get_plan, set_plan)')


SPEED_WORDS = W(' '.join([
    G.GENERAL['speed'], G.said('Sets', 'Slowed (%)'), G.said('Sets', 'Limit (%)'), G.said('Sets', 'Past limit at rep'),
    G.said('Sets', 'Partial reps'), G.GENERAL['units'], G.BLANK_EX.rstrip('.') + ', then save their answer with '
    'correct_set.', G.said('Sets', 'Note')]))


SIDES_WORDS = W(
    'For an exercise done ONE SIDE AT A TIME (get_exercises, "one_side_at_a_time"; a split squat, a one-arm row) every '
    'count is a count A SIDE: the plan\'s 7, or the user saying "7", means 7 with each side, and Reps is all the full '
    'reps in the recording (14); "Counted by" says "the plan: 7 a side" or "you said 7 a side". Its Best speed is the '
    'fastest rep of either side, its Slowed the larger of the two sides\' own slowdowns, Last the last rep of that side, '
    'and the Note gives both sides\' numbers; each rep row says its Side (1 = done first) and is compared with its own '
    'side\'s best. Compare reps only within one side.')

COUNT_WORDS = W(' '.join([
    G.said('Sets', 'Counted by', use=False), G.said('Sets', 'Actual reps', use=False),
    G.col('Sets', 'Counted by')['use'],
    'get_sets gives each set\'s "Count source": "the user said it", "the plan (an assumption)" or "no count yet", and '
    '"Worth asking how many": true only where one question is worth it (no count yet, or the movement does not show '
    'the plan\'s count clearly).',
    'Save their answer with correct_set(recording, reps): it becomes the set\'s count. Never put your own estimate in '
    'reps, and never state a count the tools did not give: only what the user says they did.', SIDES_WORDS]))

REPLAY_WORDS = W(G.said('Sets', 'Replay'))

REP_DETAIL_WORDS = W(' '.join([G.GENERAL['rep_detail']] + [G.colon('Reps', h) for h in sheet.REP_EXTRA] +
                              [G.GENERAL['rep_caution']]))

PLAN_RULE = W(G.GENERAL['plan_rule'])

COACH_PLANS = W(G.GENERAL['coach_plans'])
PROGRAM_CHANGE = W(G.GENERAL['program_change'])
EMPTY_PLAN = W(G.GENERAL['empty_plan'])
RULE_AGREED = W(G.GENERAL['rule_agreed'])
PROGRESSION_WORDS = W(G.said('Program', 'Progression'))
PROGRAM_WEIGHT = W(G.col('Program', 'Weight (lb)')['use'])
NEXT_DAY_WORDS = ('today_has_plan: true when today has a plan (rows for today, or undated plan rows). '
                  'next_training_day: the next date from today whose weekday has program rows, {date, weekday, '
                  'has_plan} (today itself when it has program rows and no set yet; null when no weekday of the '
                  'program has rows): when has_plan is false, that day has nothing planned until you write its plan.')

# the columns as the tools give them (a column added to sheet.TABLES later is listed by itself)
SETS_COLUMNS = W(G.listing('Sets', sheet.TABLES['Sets']['headers'], {
    'Recording': 'the set\'s id, used by get_reps and correct_set',
    'Replay': 'a link for the user to the set played back; left out when there is none'}))
REPS_COLUMNS = W(G.listing('Reps', [h for h in sheet.TABLES['Reps']['headers']
                                    if h not in ('Date', 'Time', 'Exercise', 'Weight (lb)', 'Recording')]))

HISTORY_BY = ('session', 'week', 'month')
HISTORY_BUDGET = 3000      # tokens, about: the finest grouping under it is the default

START_KEYS = W(
    'Each set in "recent" is compact: rec (its id, for get_reps and correct_set), start (local time to the second, '
    'HH:MM:SS; HH:MM when the recording\'s own time is not on the home server), weight (lb), reps (the count taken), '
    'count ("said" = the user gave it, "none" = no count yet, and reps is left out; left out when it is the plan\'s '
    'reps, an assumption), ask (true only where one question "how many did you do?" is worth it), best (Best speed m/s), slowed '
    '(Slowed %), past (Past limit at rep), speeds (Rep speeds m/s), eccentric (Eccentric times s), rest (legacy field, omitted by this connector), gap_s (from the end of the visible recording '
    'before to the start of this one, without verifying rest), '
    'speed_withheld (why a summary is unavailable), speed_caution (uncertainty in the mark), '
    'note (the Note column), planned_variation (prescribed), actual_variation (as stated by the user), '
    'setup and movement (this recording only, as in get_sets), '
    'warm_up (true for a set done for a warm-up plan '
    'row). A field left out is blank or does not apply, never zero. get_sets gives the same sets with every column, '
    'the full Start and End and the replay link. ' + ' '.join([
        G.said_field('Rep speeds (m/s)', use=False), G.said_field('Eccentric times (s)', use=False),
        G.said_field('Rest before (s)'), G.said_field('Setup')]))

HISTORY_WORDS = W(' '.join(G.HISTORY[k] for k in ('e1rm', 'top', 'days', 'gaps')))


STATED_KEYS = W(
    'Exercise defaults are for upcoming sets. Never apply them to an earlier recording. Fields include '
    'on (where the stick sits when off the bar, "body", "weight stack", "handle" or "moving part"), '
    'machine (the user\'s name for that machine), concentric_is ("down" or "up" when '
    'stated), starts_with ("eccentric" or "concentric" when stated), stick_moved (one sentence when the stick was moved '
    'for an exercise that already had sets), concentric_down '
    '(what the speeds mean for an exercise whose concentric moves the stick down). ' + G.MACHINE_SPEEDS)


ADDED_WORDS = W(' '.join(G.said_field(h) for h in G.FIELDS))


NOTES_COLUMNS = W(G.listing('Notes', sheet.TABLES['Notes']['headers']))
NOTES_UNTIL = W(G.said('Notes', 'Until'))
NOTES_RULES = W(
    'NOTES ARE YOUR WORKING MEMORY ACROSS CHATS. The notes in start_chat ("notes", and "ended_lately") are what earlier '
    'coaches left for you: read them before you plan or advise. When the user says something a later session should '
    'know (pain or discomfort, a missed or cut-short session, equipment that was not there, a change of schedule, how '
    'a weight felt against the plan), write a note with add_note AT ONCE, not at the end of the chat: chats end without '
    'warning. Give it the shortest end that fits ("next workout"; "next time" with the exercise; or a date). Do not '
    'rely on your app\'s own memory for anything a later coach needs: the next chat may be in another app. A note says '
    'what the user said or what happened, in a sentence a stranger could act on; it never states a diagnosis, and '
    'never a number the tools did not give. End a note (end_note) when the user says it no longer holds; to change '
    'one, end it and add a new one. When a note in ended_lately may still matter, ask the user and add it again if so; '
    'a note you have renewed more than once: ask whether it belongs in their profile (set_profile). The profile is the '
    'lasting part and is the user\'s; notes are your working memory.')

PROFILE_PARTS = W(' '.join('%s ("%s"): %s.' % (sheet.PROFILE_KEYS[n], n, G.PROFILE_SECTIONS[n]) for n in G.PROFILE_ORDER))
PROFILE_DATES = W(
    'Each section has its date in <key>_changed (YYYY-MM-DD; null = not known): when its text was written through this '
    'connector, or first seen changed by hand in the sheet. A section last changed long ago is worth confirming with '
    'the user before you build on it.')
PROFILE_EARLIER = W(
    'earlier lists what the sheet keeps from before, newest first (section, changed, ended, letters), without the '
    'words; with earlier: true each has its text too.')
PROFILE_SHAPE = W(
    'about_me, goals and program_notes (each the section\'s whole text, "" when empty, with <key>_changed and, when '
    'empty, <key>_note saying what belongs there and who states it); other_sections (only when the user made a section '
    'of their own in the sheet: section, text, changed); earlier.')


DELETE_RULE = W(G.GENERAL['delete_rule'].replace('is corrected, not', 'is corrected (correct_set), not'))
DELETED_WORDS = W(G.GENERAL['deleted'] + ' get_sets gives "deleted_by_day" (only when there are some): how many sets the '
                  'user deleted on each day of the period, so a set you remember that is gone was deleted, not lost.')
HEALTH_WORDS = W(
    'If you can read the user\'s health data in this chat (heart rate from a watch, for example), each set\'s Start and '
    'End (get_sets, to the second) let you look at it during and after the set; if you cannot, say nothing about it.')
NOTE_ITEM_WORDS = W(
    'Each note: id (to end it), text, until (when it ends, in plain words), exercise (when it is about one), written '
    '(local time); end_not_readable: true for a row a person typed whose end cannot be read (it is given as live and '
    'named in left_out: ask the user when it should end, end it and add it again with a proper end).')

SETUP_PROPERTIES = {
    'stick_on': {'type': 'string', 'enum': list(HIST.TD.ON_VALUES),
                 'description': 'Use bar for a loaded barbell and handle for a machine grip or cable attachment.'},
    'machine': {'type': 'string', 'maxLength': 48,
                'description': 'A short, consistent name identifying this machine, in plain text.'},
    'concentric_is': {'type': 'string', 'enum': ['up', 'down'],
                      'description': 'Which way the stick moves during effort. Only a handle or moving part can go down.'},
    'starts_with': {'type': 'string', 'enum': ['eccentric', 'concentric'],
                    'description': 'The first action, lowering the weight (eccentric) or lifting it (concentric).'},
}

MOVEMENT_FIELDS = ['origin', 'before', 'first', 'after', 'sides']
MOVEMENT_SCHEMA = {
    'type': ['object', 'null'],
    'description': ('Complete replacement using only what the user stated or confirmed. Use unknown for '
                    'unstated details. Omit movement to keep existing facts. Send null only to clear.'),
    'properties': {
        'origin': {'type': 'string', 'enum': ['floor', 'rack', 'in_position', 'other', 'unknown']},
        'before': {'type': 'string', 'enum': ['none', 'once', 'each_rep', 'unknown'],
                   'description': 'How often the user picks up or positions the weight before a working rep.'},
        'first': {'type': 'string', 'enum': ['raise', 'lower', 'unknown'],
                  'description': 'Weight direction on the first working half, independent of pickup or sensor travel.'},
        'after': {'type': 'string', 'enum': ['put_away', 'rerack', 'none', 'unknown']},
        'sides': {'type': 'string', 'enum': ['together', 'blocks', 'alternating', 'one_side', 'unknown'],
                  'description': 'blocks means one side then the other. one_side means only one side in this set.'},
        'source': {'type': 'string', 'enum': ['confirmed']},
        'detail': {'type': 'string', 'maxLength': 160, 'description': 'Optional plain text in the user’s words.'},
    },
    'required': MOVEMENT_FIELDS + ['source'], 'additionalProperties': False,
}

TOOLS = [
    dict(name='start_chat', title='Start a chat: everything a coach needs, in one call',
         description=(
             'CALL THIS FIRST after any required account check. ' + G.COACH_EVIDENCE + 'One read-only call that gives what a coach needs to '
             'start, so that a new chat knows the user without five other calls. It returns: the user\'s profile in three '
             'sections with their dates, as get_profile gives it (about_me, goals, program_notes, each with <key>_changed; '
             'read them first: About me says how they want to be coached, Goals what they want, Program notes why the '
             'program is what it is); notes (the live notes '
             'earlier coaches left, as get_notes gives them: read them before you plan or advise) and ended_lately '
             '(those ended in the last 7 days, each with why); a note about an exercise of the day is also given inside '
             'that exercise\'s entry; today (date, weekday, '
             'comes_from, the_stick_shows, planned_variations (when prescribed, by one-based item in the stick list), '
             'today_has_plan and next_training_day, as get_plan gives them: ' +
             NEXT_DAY_WORDS + ' ' + COACH_PLANS + '); exercises: one entry per exercise of today\'s '
             'plan in the plan\'s order (with no plan for today: the exercises of the last 3 days trained, and '
             'exercises_from says so), each with recent (the last 3 days on which it was recorded, every set of each, '
             'oldest first) and history (a little history over the whole time: first date recorded, days trained, and '
             'at most 12 points, by week while that covers 12 weeks or fewer, else by month or by several months: period, '
             'e1rm, top, days); an exercise never recorded says so. Exercises are matched by name ignoring case and '
             'spacing. consistency: days trained and sets recorded in each of the last 8 weeks (from Monday, this week '
             'included). stick: when the stick was last heard from, its battery and sets that reached the home server '
             'but are not in the sheet yet (stick_status has the rest). times: the time zone. ' + START_KEYS + ' ' +
             HISTORY_WORDS + ' ' + NOTE_ITEM_WORDS + ' Use get_history for trends over weeks and months, get_sets for any other days, '
             'get_reps for one set rep by rep (tempo, sticking point, tilt and path). ' + STATED_KEYS + ' ' +
             G.MOVEMENT_DEFAULTS + ' ' + G.MOVEMENT_CHAT),
         inputSchema={'type': 'object', 'properties': {}, 'additionalProperties': False},
         annotations={'readOnlyHint': True, 'openWorldHint': False}),
    dict(name='setup_status', title='Check Workout Buddy setup',
         description=(
             'Use after start_chat when the user wants help getting started. Read-only for this account. '
             'Reports which profile sections are filled, program and plan coverage, active pairings (null when '
             'unavailable), last contact, last plan request, sets in the log, pending uploads and one next step. '
             'For one hosted stick, device.plan_loaded compares its recent signed report with today’s plan. '
             'Null means unknown. Check stage and next_step again after each change. Only the user can confirm '
             'what the display shows. Never request a QR code or password.'),
         inputSchema={'type': 'object', 'properties': {}, 'additionalProperties': False},
         annotations={'readOnlyHint': True, 'openWorldHint': False}),
    dict(name='get_history', title='Trends over weeks, months or a year',
         description=(
             'The user\'s history, for questions about strength and consistency over time ("how has my squat gone this '
             'year", "how often have I trained"): for each exercise (or the one named), one row per period: period, '
             'days, sets, top, e1rm, slowed. by: "session" (one row per day trained), "week" (from Monday) or "month"; '
             'left out, the finest of those that keeps the answer short (about 3,000 tokens), and the answer says '
             'which it used and over what dates (from the first set recorded, or the exercise\'s first, to today). '
             'Plus consistency over the same dates: days trained and sets recorded per week (per month when by is '
             'month), and the longest stretch of days with no set between two training days. ' + HISTORY_WORDS + ' ' +
             W(G.HISTORY['slowed'] + ' ' + G.HISTORY['speeds_from']) + ' ' + STATED_KEYS + ' ' + W(G.GENERAL['checked'])),
         inputSchema={'type': 'object', 'properties': {
             'exercise': {'type': 'string', 'description': 'One exercise\'s name as in get_sets (case and spacing do not '
                          'matter); left out = every exercise, one block each.'},
             'by': {'type': 'string', 'enum': list(HISTORY_BY), 'description': 'session, week or month; left out = the '
                    'finest that keeps the answer short.'}},
             'additionalProperties': False},
         annotations={'readOnlyHint': True, 'openWorldHint': False}),
    dict(name='get_sets', title='Read the recorded sets',
         description=(
             G.COACH_EVIDENCE + 'The sets the user recorded in the last N days, oldest first, one row per set: ' + SETS_COLUMNS +
             '; and, worked out by the home server (not columns of the sheet): ' + W(G.listing('', list(G.FIELDS), {
                 h: G.FIELDS[h]['short'] for h in G.FIELDS})) + '. ' + ADDED_WORDS + ' ' +
             SPEED_WORDS + ' ' + COUNT_WORDS + ' ' + REPLAY_WORDS + ' ' + DELETED_WORDS +
             ' Use days=1 for today alone. At most 300 sets are returned. Use get_history for longer periods '
             'and get_reps for the individual readings of one set.'),
         inputSchema={'type': 'object', 'properties': {
             'days': {'type': 'integer', 'minimum': 1, 'maximum': 365, 'default': 7,
                      'description': 'How many days back, today included (1 = today only). Default 7.'}},
             'additionalProperties': False},
         annotations={'readOnlyHint': True, 'openWorldHint': False}),
    dict(name='get_reps', title='Read one set rep by rep',
         description=(
             'Respect coach_evidence.speed_use before using measurements. The rep-by-rep rows of one set: ' + REPS_COLUMNS + ', and the set\'s replay link when it has one. '
             'planned_variation and actual_variation give the prescribed and stated variations when known. ' +
             W(G.said_field('Setup').replace('"Setup"', 'setup')) + ' ' +
             G.said_field('Movement').replace('"Movement"', 'movement') + ' '
             'phase_context gives concentric_is (blank for unknown handle direction, up by convention on older '
             'rows without setup), rep_order (eccentric first, '
             'concentric first or blank if unknown) and stick_on when recorded. Rep rows alone cannot confirm the '
             'set count. Use get_sets for the count and its source. Where at least three full descents have '
             'usable speed and start time, eccentric_timing gives median duration and median absolute deviation '
             'in seconds, used and full_reps, separately per side. Excluded reps can affect this comparison. ' +
             W(G.GENERAL['speed'] + ' ' + G.GENERAL['units']) + ' ' + REP_DETAIL_WORDS + ' ' + REPLAY_WORDS),
         inputSchema={'type': 'object', 'properties': {
             'recording': {'type': 'string', 'description': 'The set\'s id from get_sets ("Recording"), for example '
                           '"001-20261223-1000"; its number alone ("001") is enough.'}},
             'required': ['recording'], 'additionalProperties': False},
         annotations={'readOnlyHint': True, 'openWorldHint': False}),
    dict(name='get_plan', title='What the stick shows today, and the plans for other days',
         description=(
             'What the stick will show today and where it comes from: "plan for <date>" (the Plan rows for today), '
             '"plan (undated rows)" (Plan rows with no date, which apply EVERY day until removed), or "nothing" (no '
             'plan for today: nothing is planned, whatever the program holds for the weekday. Lift needs a '
             'planned exercise to start recording). ' + PLAN_RULE + ' Returns: today (date and weekday), comes_from, '
             'the_stick_shows (eligible rows, not a receipt), delivery_warning if the plan needs attention, '
             'planned_variations (when prescribed, by one-based item in that list, visible on Today), ' +
             NEXT_DAY_WORDS + ' Also the rows that '
             'apply today as they are in the sheet, the undated plan rows, the plans written for LATER days (by '
             'date), how many past days still have plan rows (never used again), rows the stick cannot use under '
             '"left_out" with the tab, row and reason, and when the stick last fetched its plan. Use get_program for '
             'the schedule and its rules. ' + COACH_PLANS + ' ' + W(G.GENERAL['row_note']) + ' ' +
             W(G.said('Plan', 'Variation'))),
         inputSchema={'type': 'object', 'properties': {}, 'additionalProperties': False},
         annotations={'readOnlyHint': True, 'openWorldHint': False}),
    dict(name='set_plan', title='Write one day\'s plan',
         description=(
             'Writes ONE DAY\'s workout: the Plan rows for `date` are replaced WHOLE with these rows (send every '
             'exercise of that day, not just a change); plans for other days, and the program, are not touched. The '
             'plan is what the stick shows on that date; the program is never shown on the stick. ' + COACH_PLANS +
             ' Use it for the next training day\'s workout written from the program, for today\'s workout as agreed '
             'with the user, or for one day that differs (a lighter day, a swapped exercise, the program\'s "Day A" '
             'made today\'s plan). ' + EMPTY_PLAN + ' Do NOT edit the program (set_program) to change a single day. '
             'date: "YYYY-MM-DD", the home server\'s local date' + TZ_WORDS + ', default today; or '
             '"undated" for rows that apply EVERY day until removed (an empty '
             'list with "undated" removes them). Rules for each row (the stick\'s): exercise 1 '
             'to 32 plain letters (it is shown on a small screen: "Romanian deadlift", not a long description); '
             'weight_lb 0 to 1000 pounds or left out; sets 1 to 20 (left out = 1); reps 1 to 50 or left out; '
             'limit_pct is the slowdown mark in percent relative to the fastest full rep. A crossing is '
             'strictly above the mark. Set it to 10 through 40, '
             '0 = Off, left out = the stick\'s own Limit setting (20% unless the user changed it); note: up to 300 letters '
             'for the user (cues, rest; a note starting "warm-up" marks a warm-up row), not shown on the stick; at most 64 '
             'rows. Check setup_status before planning more than 16 rows on older firmware. The stick shows the next planned set ("Overhead press, '
             '65 lb, set 1 of 2, 5 reps") and labels each recorded set with it, so nobody types afterwards. If any '
             'row breaks a rule NOTHING is written and the answer says which row and why: fix it and send the whole '
             'day again. The answer says what the stick shows today and from where, and when it last fetched a plan. '
             + G.MOVEMENT_PROMPT),
         inputSchema={'type': 'object', 'properties': {
             'rows': {'type': 'array', 'maxItems': sheet.MAX_PLAN, 'description': 'The whole plan for that day, in order ([] '
                      'removes that day\'s plan: nothing is planned that day).',
                      'items': {'type': 'object', 'properties': {
                          'exercise': {'type': 'string', 'description': 'Name, 1 to 32 plain letters.'},
                          'weight_lb': {'type': 'number', 'description': 'Pounds on the bar, 0 to 1000.'},
                          'sets': {'type': 'integer', 'minimum': 1, 'maximum': 20},
                          'reps': {'type': 'integer', 'minimum': 1, 'maximum': 50, 'description': 'Reps per set.'},
                          'variation': {'type': 'string', 'maxLength': G.VARIATION_MAX,
                                        'description': W(G.said('Plan', 'Variation'))},
                          'limit_pct': {'type': 'integer', 'minimum': 0, 'maximum': 40,
                                        'description': 'The slowdown mark in %: 10 to 40, or 0 for Off.'},
                          'note': {'type': 'string', 'description': 'For the user, up to 300 letters.'}},
                          'required': ['exercise'], 'additionalProperties': False}},
             'date': {'type': 'string', 'description': 'The day this plan is for, "YYYY-MM-DD" (the home server\'s local '
                      'date' + TZ_WORDS + '); default today. Not a past day (except with an empty list, to tidy up). '
                      '"undated" = rows that apply every day until removed.'}},
             'required': ['rows'], 'additionalProperties': False},
         annotations={'readOnlyHint': False, 'destructiveHint': True, 'idempotentHint': True, 'openWorldHint': False}),
    dict(name='get_program', title='Read the program: the schedule and its rules',
         description=(
             'The PROGRAM: the user\'s schedule and its rules, what you write each plan from. It is never shown on the '
             'stick. One row per exercise, in order within a day: day, exercise, weight_lb (the weight the exercise '
             'stands at now), sets, reps, limit_pct, note, progression. ' + PROGRESSION_WORDS + ' ' + PROGRAM_WEIGHT +
             ' A row whose day is a weekday (Mon to Sun) is what that weekday\'s plan is written from; a row with '
             'another label ("A", "Day 2", "Upper") is a day not tied to a weekday. ' + PLAN_RULE + ' ' + COACH_PLANS +
             ' Returns rows (in the shape set_program takes, so you can change them and send them all back), by_day '
             '(each day\'s rows as checked, and when they are used), rows that break a rule under "left_out", and '
             'what the stick shows today and from where.'),
         inputSchema={'type': 'object', 'properties': {}, 'additionalProperties': False},
         annotations={'readOnlyHint': True, 'openWorldHint': False}),
    dict(name='set_program', title='Write the weekly program',
         description=(
             'When you change the program, bring the user\'s "Program notes" up to date in the same conversation '
             '(set_profile, section program_notes), so the next coach knows why; the cycle (how long, where it is '
             'now, when it started) goes there too. '
             'Replaces the PROGRAM (the schedule and its rules; never shown on the stick) WHOLE with these rows: send '
             'every row of every day, not just a change (read get_program first; what you leave out is gone; an empty '
             'list empties the program). ' + PROGRAM_CHANGE + ' ' + RULE_AGREED + ' get_program_samples gives four '
             'sample rules, as examples. progression: ' + PROGRESSION_WORDS + ' Up to %d letters. weight_lb is the '
             'weight the exercise stands at now. ' % G.PROGRESSION_MAX + 'day: a weekday ("Monday" or "Mon": the rows '
             'that weekday\'s plan is written from), or another label of up to 20 letters ("A", "Day 2", "Upper") for '
             'a day that is not tied to a weekday. Rows of one day are done in the order given. Each row also follows '
             'the plan\'s rules: exercise 1 to 32 plain letters; weight_lb 0 to 1000 pounds or left out; sets 1 to '
             '20 (left out = 1); reps 1 to 50 or left out; limit_pct (the slowdown mark; how it is '
             'used is their preference) 10 to 40, 0 = Off, left out = the stick\'s own Limit setting; note up to 300 letters '
             'for the user (a note starting "warm-up" marks a warm-up row), not shown on the stick; at most 64 rows a day and 112 '
             'in all. If any row breaks a rule NOTHING is written and the answer says which row and why. The answer '
             'says what each day holds and what the stick shows today and from where. ' + G.MOVEMENT_PROMPT),
         inputSchema={'type': 'object', 'properties': {
             'rows': {'type': 'array', 'maxItems': 112, 'description': 'The whole program, every day, in order.',
                      'items': {'type': 'object', 'properties': {
                          'day': {'type': 'string', 'description': 'A weekday ("Monday", "Mon") or a label ("Day A"), '
                                  'up to 20 letters.'},
                          'exercise': {'type': 'string', 'description': 'Name, 1 to 32 plain letters.'},
                          'variation': {'type': 'string', 'maxLength': G.VARIATION_MAX,
                                        'description': W(G.said('Plan', 'Variation'))},
                          'weight_lb': {'type': 'number', 'description': 'Pounds on the bar, 0 to 1000.'},
                          'sets': {'type': 'integer', 'minimum': 1, 'maximum': 20},
                          'reps': {'type': 'integer', 'minimum': 1, 'maximum': 50, 'description': 'Reps per set.'},
                          'limit_pct': {'type': 'integer', 'minimum': 0, 'maximum': 40,
                                        'description': 'The slowdown mark in %: 10 to 40, or 0 for Off.'},
                          'note': {'type': 'string', 'description': 'For the user, up to 300 letters.'},
                          'progression': {'type': 'string', 'description': 'The rule in plain words for how this '
                                          'exercise\'s weight moves, up to %d letters; on one row of an exercise it '
                                          'holds for its other rows.' % G.PROGRESSION_MAX}},
                          'required': ['day', 'exercise'], 'additionalProperties': False}}},
             'required': ['rows'], 'additionalProperties': False},
         annotations={'readOnlyHint': False, 'destructiveHint': True, 'idempotentHint': True, 'openWorldHint': False}),

    dict(name='get_program_samples', title='Four sample programs: rules a coach can copy into the program',
         description=(
             'Four sample programs, each a name, a rule that can be copied into a program row\'s progression, and one '
             'line on the cycle where it has one. ' + W(G.SAMPLES_NOTE) + ' No sheet is read.'),
         inputSchema={'type': 'object', 'properties': {}, 'additionalProperties': False},
         annotations={'readOnlyHint': True, 'openWorldHint': False}),
    dict(name='get_profile', title='Read the user\'s profile: About me, Goals, Program notes',
         description=('The user\'s notes for a coach, in three sections: ' + PROFILE_PARTS + ' Read them before '
                      'planning: what "About me" says about how to coach wins over any default. The answer: ' +
                      PROFILE_SHAPE + ' ' + PROFILE_DATES + ' ' + PROFILE_EARLIER),
         inputSchema={'type': 'object', 'properties': {
             'earlier': {'type': 'boolean', 'description': 'true: give the words of the earlier versions too.'}},
             'additionalProperties': False},
         annotations={'readOnlyHint': True, 'openWorldHint': False}),
    dict(name='set_profile', title='Write one section of the user\'s profile',
         description=('Writes ONE section of the user\'s profile: section is "about_me", "goals" or "program_notes"; '
                      'text is that section\'s WHOLE new text (read get_profile first and send back all of the section '
                      'with your change, since what you leave out is no longer its text). Blank lines separate '
                      'paragraphs (each is a row in the sheet). Up to 20,000 letters; "" empties the section. The other '
                      'sections are not touched, and the former text of this one is kept in the sheet as an earlier '
                      'version (a text written earlier the same day is simply replaced); the same text again writes nothing. Write only what the user told you or agreed to. '
                      'goals: only the user states a goal; write down what they said, never a goal of your own or one '
                      'changed to fit a program. program_notes: why the program is what it is; write them when the user '
                      'agrees, and bring them up to date when you change the program. If "About me" holds goals or '
                      'program reasoning from before the sections existed, you may OFFER to move them to their section, '
                      'and do so only on the user\'s yes, in two calls: write that section, then write about_me without '
                      'those lines.'),
         inputSchema={'type': 'object', 'properties': {
             'section': {'type': 'string', 'enum': ['about_me', 'goals', 'program_notes'],
                         'description': 'Which section: about_me, goals or program_notes.'},
             'text': {'type': 'string', 'description': 'The section\'s whole new text.'}},
             'required': ['section', 'text'], 'additionalProperties': False},
         annotations={'readOnlyHint': False, 'destructiveHint': True, 'idempotentHint': True, 'openWorldHint': False}),
    dict(name='correct_set', title='Correct what a set was, or say how many reps it really was',
         description=(
             'Fix what a recorded set was, when the user says so ("that was 115, not 120", "that was a row, not a '
             'deadlift"), or fill a blank Exercise or Weight with what they told you. The exercise and weight are '
             'written to the set\'s row and every one of its rep rows (they replace what was there, also what was '
             'typed). note (optional) is a remark on the set ("left shoulder sore", "belt on"): it is put after the '
             'stick\'s own remarks in the Note column as "said: ...", replacing anything said before ("" removes it). '
             'reps (optional) is how many reps the user SAYS they did in this set: a number ("7") or runs ("7+7" for 7 a '
             'side, "5+5+5"). It is their answer to "how many did you do?", never your estimate. It is written to the '
             'set\'s "Actual reps" and becomes the set\'s count; it also teaches the counting that is being built (the '
             'set\'s exercise must be known: give exercise too if the row\'s is blank): within about a minute the set\'s '
             'row and rep rows are worked out again for it and corrected in place. Save it '
             'whenever the user says a number different from the set\'s Reps (a count "from the plan" is only an '
             'assumption), or gives one for a set with no count yet. Ask for it only where get_sets says "Worth asking '
             'how many", and suggest no number. Give exercise, weight_lb, note, reps or variation together as needed. '
             'To correct this set\'s setup, send only recording and setup. Use the facts the user confirmed for this '
             'recording. For expected movement send only recording and movement (null suppresses it for this set). '
             'Upcoming sets keep their defaults. The speeds are measurements and cannot be changed here.'),
         inputSchema={'type': 'object', 'properties': {
             'recording': {'type': 'string', 'description': 'The set\'s id from get_sets, or its number ("001").'},
             'movement': MOVEMENT_SCHEMA,
             'setup': {'type': 'object', 'properties': SETUP_PROPERTIES, 'required': ['stick_on'],
                       'additionalProperties': False,
                       'description': 'Correct this set only. Include all known setup facts for this recording.'},
             'exercise': {'type': 'string', 'description': 'What it really was, 1 to 32 plain letters.'},
             'weight_lb': {'type': 'number', 'description': 'What was really on the bar, in pounds, 0 to 1000.'},
             'note': {'type': 'string', 'description': 'A remark on the set, up to 300 letters.'},
             'variation': {'type': 'string', 'maxLength': G.VARIATION_MAX,
                           'description': 'How the user says they did this set. Empty text clears the actual variation. '
                                          'The prescription and rep count stay unchanged.'},
             'reps': {'type': ['integer', 'string'], 'description': 'How many reps the user says they did: a whole number '
                      '0 to 200 ("7"), or runs joined by "+" ("7+7").'}},
             'required': ['recording'], 'additionalProperties': False, 'minProperties': 2,
             'if': {'anyOf': [{'required': ['setup']}, {'required': ['movement']}]}, 'then': {'maxProperties': 2}},
         annotations={'readOnlyHint': False, 'destructiveHint': True, 'idempotentHint': True, 'openWorldHint': False}),

    dict(name='delete_set', title='Delete a set the user says was not a real set',
         description=(
             'Deletes one recorded set from the log, for when the user says it was not a real set: an accidental press '
             'of the stick\'s button, a test, or a set they do not want in the log. ' + DELETE_RULE + ' The set\'s row '
             'in Sets and all its rows in Reps are removed, and afterwards it is in no tool\'s answer (get_sets, '
             'get_reps, get_history, start_chat) and not on the Today page. Its recording is kept on the home server. '
             'The answer says what was deleted (was: date, time, exercise, weight_lb, reps as they were) and how to put '
             'it back: restore_set(recording). Deleting a set that is deleted already changes nothing.'),
         inputSchema={'type': 'object', 'properties': {
             'recording': {'type': 'string', 'description': 'The set\'s id from get_sets ("Recording"), or its number '
                           '("001").'}},
             'required': ['recording'], 'additionalProperties': False},
         annotations={'readOnlyHint': False, 'destructiveHint': True, 'idempotentHint': True, 'openWorldHint': False}),
    dict(name='restore_set', title='Put back a deleted set',
         description=(
             'Puts back a set that was deleted (by delete_set, on the Today page or on the home server), when the user '
             'asks: its rows are written to the log again, counted from its recording as when it arrived, with the '
             'exercise and weight its row had, what was said in its Note and any count the user gave. Putting back a '
             'set that is not deleted is refused and changes nothing.'),
         inputSchema={'type': 'object', 'properties': {
             'recording': {'type': 'string', 'description': 'The deleted set\'s id, as delete_set gave it, or its number.'}},
             'required': ['recording'], 'additionalProperties': False},
         annotations={'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False}),
    dict(name='get_exercises', title='Every exercise and how far the stick has got in learning it',
         description=(
             'Every exercise in the log (recorded, planned, or with a count given), with state: ' +
             W(G.col('Exercises', 'State')['means']) + '. ' + W(G.col('Exercises', 'State')['use']) +
             ' counted_sets: ' + W(G.col('Exercises', 'Counted sets')['means']) + '; days: ' +
             W(G.col('Exercises', 'Days')['means']) + '; count_given: ' + W(G.col('Exercises', 'Count given')['means']) +
             '. A count the user says is saved with correct_set(recording, reps). Also, as the user set them on their '
             'Today page (defaults for upcoming sets, with machine when named): ' +
             W(' '.join(G.colon('Exercises', h, use=False) for h in sheet.EXERCISE_STICK)) +
             ' (plates_lb, once for all). Plan weights those plates can make on that bar. And one_side_at_a_time: ' +
             W(G.col('Exercises', sheet.ONE_SIDE)['means']) + '; concentric_is: ' +
             W(G.col('Exercises', sheet.CONCENTRIC_IS)['short']) + ' (blank on a handle or moving part means unknown); starts_with: ' +
             W(G.col('Exercises', sheet.STARTS_WITH)['short']) + ' ("" = not stated yet: each set is read from its movement); '
             'stick_moved: one sentence when the stick was moved for an exercise that already had sets (set_exercise '
             'changes all of these). ' + G.MOVEMENT_DEFAULTS),
         inputSchema={'type': 'object', 'properties': {}, 'additionalProperties': False},
         annotations={'readOnlyHint': True, 'openWorldHint': False}),
    dict(name='set_exercise', title='Change upcoming sets for an exercise',
         description=(
             'Save what the user says for upcoming sets. For one recording use correct_set with setup or movement. '
             'Give at least one setting. ' + W(G.SETUP_ASK) + ' ' + G.MOVEMENT_ASK + ' '
             'Only movement is variation-specific. Other settings apply to the exercise. Returns the saved '
             'movement record with its description and missing fields, or null after clearing. '
             'one_side_at_a_time: true when the exercise is done ONE SIDE AT A TIME (one leg or one arm, then the other, '
             'in one recording), false for both sides together (the default). ' +
             W(G.col('Exercises', sheet.ONE_SIDE)['use']) + ' '
             'stick_on: ' + W(G.col('Exercises', 'Stick on')['means'].replace('{who}', 'the user')) + '. ' +
             W(G.col('Exercises', 'Stick on')['use'].replace('{who}', 'the user')) + ' '
             'concentric_is: ' + W(G.col('Exercises', sheet.CONCENTRIC_IS)['means']) + '. ' +
             W(G.col('Exercises', sheet.CONCENTRIC_IS)['use']) + ' '
             'starts_with: ' + W(G.col('Exercises', sheet.STARTS_WITH)['means']) + '. ' +
             W(G.col('Exercises', sheet.STARTS_WITH)['use']) + ' An empty string for machine, concentric_is or starts_with '
             'clears it (not stated). Earlier sets keep their saved setup through recounts. Changing one_side_at_a_time still '
             'applies when a set is counted again.'),
         inputSchema={'type': 'object', 'properties': {
             'exercise': {'type': 'string', 'description': 'The exercise\'s name as in get_sets or the plan.'},
             'movement': MOVEMENT_SCHEMA,
             'variation': {'type': 'string', 'maxLength': G.VARIATION_MAX,
                           'description': 'Exact variation for movement only. Omitted or empty means unnamed.'},
             'one_side_at_a_time': {'type': 'boolean', 'description': 'true: done one side, then the other, and every '
                                    'count is a count a side; false: both sides together.'},
             'stick_on': SETUP_PROPERTIES['stick_on'],
             'machine': SETUP_PROPERTIES['machine'],
             'concentric_is': dict(SETUP_PROPERTIES['concentric_is'], enum=['up', 'down', '']),
             'starts_with': {'type': 'string', 'enum': ['eccentric', 'concentric', ''],
                             'description': 'Which half each rep starts with, as the user says; "" clears it '
                                            '(not stated: each set is then read from its movement).'}},
             'required': ['exercise'], 'additionalProperties': False, 'minProperties': 2,
             'if': {'required': ['variation']}, 'then': {'required': ['movement']}},
         annotations={'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False}),
    dict(name='add_note', title='Leave a note for later coaches (with an end)',
         description=(
             'Write one note in the sheet\'s Notes tab for every later coach, in this app or another: AT ONCE when the '
             'user says something a later session should know, not at the end of the chat. until is required (with '
             'none, nothing is written). ' + NOTES_UNTIL + ' At most %d live notes: at the limit nothing is written and '
             'the answer lists the live ones to end one first. A note is never edited: to change one, end it '
             '(end_note) and add a new one. The tab\'s columns: ' % NOTES.LIVE_MAX + NOTES_COLUMNS + '. Returns the '
             'note as stored and, in plain words, when it will end. ' + NOTES_RULES),
         inputSchema={'type': 'object', 'properties': {
             'text': {'type': 'string', 'maxLength': NOTES.TEXT_MAX, 'description': 'The note: what the user said or what '
                      'happened, in a sentence a stranger could act on (up to %d letters). No diagnosis, no number the '
                      'tools did not give.' % NOTES.TEXT_MAX},
             'until': {'type': 'string', 'description': 'When it ends: "next workout", "next time" (with exercise) or a '
                       'date YYYY-MM-DD at most 12 weeks ahead. The shortest that fits.'},
             'exercise': {'type': 'string', 'description': 'The exercise it is about, as in get_sets (needed with "next '
                          'time"; with another end it only says what the note is about).'}},
             'required': ['text', 'until'], 'additionalProperties': False},
         annotations={'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': False, 'openWorldHint': False}),
    dict(name='end_note', title='End a note now',
         description=(
             'Ends a live note now (its Ended cell gets today\'s date and "ended by the coach: <reason>"). Use it when '
             'the user says the note no longer holds, or to change a note (end it, then add_note the new one). The '
             'note stays in the tab as history; nothing is deleted.'),
         inputSchema={'type': 'object', 'properties': {
             'id': {'type': ['integer', 'string'], 'description': 'The note\'s id, as get_notes or start_chat give it.'},
             'reason': {'type': 'string', 'maxLength': NOTES.REASON_MAX, 'description': 'Why, in a few words ("the knee '
                        'is fine again").'}},
             'required': ['id'], 'additionalProperties': False},
         annotations={'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False}),
    dict(name='get_notes', title='Read the notes earlier coaches left',
         description=(
             'The live notes (what earlier coaches left, each with when it ends) and those ended in the last N days '
             '(each with when and why it ended; default 7). start_chat already gives the same for 7 days. ' +
             NOTE_ITEM_WORDS + ' ' + W(G.said('Notes', 'Ended'))),
         inputSchema={'type': 'object', 'properties': {
             'ended_days': {'type': 'integer', 'minimum': 0, 'maximum': NOTES.ENDED_DAYS_MAX, 'default': NOTES.ENDED_DAYS,
                            'description': 'Ended notes of how many days back, today included (0 = none). Default 7.'}},
             'additionalProperties': False},
         annotations={'readOnlyHint': True, 'openWorldHint': False}),
    dict(name='stick_status', title='Is the stick in touch?',
         description=(
             'When the stick last spoke to the user\'s home server (the one that writes the sheet; this answer\'s field '
             'names call it "the service") and by which road, its battery as last reported, the newest set that reached '
             'the home server, sets that reached the home server but are not in the sheet yet, and the stick\'s last report from away (sets it holds and has sent). Use it '
             'before saying a set is missing: "your last set has not arrived yet" instead of guessing. A set reaches '
             'the sheet a few seconds after the user stops it when the stick is on Wi-Fi or a phone hotspot; with no '
             'network it waits on the stick and is sent later.'),
         inputSchema={'type': 'object', 'properties': {}, 'additionalProperties': False},
         annotations={'readOnlyHint': True, 'openWorldHint': False}),
]
TOOL_NAMES = {t['name'] for t in TOOLS}

INSTRUCTIONS = (
    'In everything this connector says, "the user" is the lifter whose workout log this is and the person you are '
    'talking to. '
    'When asked to help get started, follow start_chat with setup_status. Give just the next action in plain '
    'language. Resume from stage after interruptions. Recheck setup_status after each change. Never repeat '
    'a recording to test delivery. Check get_sets and get_reps for the intended new set before declaring success. '
    'Leave USB, Wi-Fi, sign-in and pairing to the user. Never ask for passwords, invitation links or QR codes. '
    'Ask only for missing details such as goals, experience, equipment and training days. Offer to save what '
    'they approve with set_profile, and a weekly schedule with set_program if wanted. Neither is required for '
    'a first workout. Preserve existing entries. Confirm the date and exercises before set_plan, then read back '
    'with get_plan. Respect rest days and plans already written. Confirm the exercise on the stick with the user. '
    'After the first set verify it in get_sets, check stick_status if missing and offer its replay if present. '
    'Ask how many reps the lifter actually did if unconfirmed. Explain any assumed count. Ask before using '
    'correct_set and check the same recording again after correction. '

    'This connector is the user\'s workout log, written by "the stick", a motion sensor they clip to the barbell, '
    'through their home server into a Google Sheet. After any required account check, start every chat with '
    'start_chat: one call gives their profile ("About me", "Goals", "Program notes"), '
    'the notes earlier coaches left, today\'s plan, the last 3 days of each of today\'s exercises (every set with its rep speeds and any recording gap before '
    'it), a small history of each, how often they trained in the last 8 weeks and whether the stick is in touch. Use '
    'get_history for trends over weeks, months or a year (e1RM, the heaviest working set, days trained, mean slowdown, '
    'consistency). For one known recording use get_set_context to read its count, source, measurements and '
    'earlier sets with the same recorded load and reps. Check unverified_fields, count sources, reported blocks '
    'and sync before comparing. A missing match does not mean there was no earlier work. Use get_sets to find '
    'recording IDs and get_reps for details. Set rows give upward speeds ("Rep speeds (m/s)") and downward times ("Eccentric times (s)", '
    'with "Rep order"). get_reps adds phase context, tempo, downward speed and travel, sticking point, tilt and path. '
    + W(G.FACTS_ASK) + ' ' + G.MOVEMENT_ASK + ' ' + G.MOVEMENT_CHAT + G.MOVEMENT_PROMPT + ' ' + G.COACH_EVIDENCE + NOTES_RULES + ' ' + HEALTH_WORDS +
    ' You are their coach: read what they did (get_sets, get_reps), their '
    'profile (get_profile), the PROGRAM (get_program) and what the stick shows today (get_plan). The program is the '
    'schedule and its rules: which days, which exercises, sets and reps, the slowdown mark, the weight each exercise '
    'stands at now and a rule for how that weight moves ("progression"); it is never shown on the stick. A plan is one '
    'date\'s workout (set_plan with a date, default today) and is what the stick shows; a day with no plan has nothing '
    'planned. ' + COACH_PLANS + ' ' + PROGRAM_CHANGE + ' ' + EMPTY_PLAN + ' ' + RULE_AGREED + ' The cycle (how long, '
    'where it is now, when it started) is in "Program notes". Correct a set when they tell you what it really was (correct_set). ' + DELETE_RULE.replace(
        'Delete a set only', 'Delete a set (delete_set) only', 1) + ' Speeds describe the stick\'s movement in '
    'm/s. Weights are in pounds (lb), the log\'s unit. Never guess a blank exercise or weight: '
    'ask them. If a set they mention is missing, check stick_status. The stick learns to count each exercise from the '
    'user\'s own sets (get_exercises: "ready" or "learning"; "learning" is normal for a new exercise and needs nothing '
    'but more sets), but a set\'s count does not come from that learning yet: a set\'s Reps is what the user said, '
    'else the plan\'s reps (an ASSUMPTION that the plan was done: do not ask about every such set), else there is no '
    'count yet (Reps blank). When the user says a different number, save it with correct_set(recording, reps). Ask how '
    'many they did once, and only where get_sets says "Worth asking how many" (no count yet, or the movement does not '
    'show the plan\'s count clearly), with no number suggested, and save the answer with correct_set. Never state a '
    'count the tools did not give. Older rows may carry longer words in "Counted by" that say how the count was worked '
    'out at the time: they are not something to raise. '
    'For an exercise done one side at a time (get_exercises; set_exercise only when the user says so) every count is a '
    'count a side ("7" = 7 with each side) and its speeds are kept side by side: compare reps only within one side. '
    'Each set has a replay page (get_sets, "Replay"): a link the user can open on their own devices (it is private and '
    'will not open for you); offer it when they ask how a set looked. '
    'Never invent a link. The sheet has its own "Guide" tab, written by the home server from the same '
    'words as these descriptions, so the sheet explains its tabs and columns to anyone who reads it another way. '
    'HOW TO COACH IS THE USER\'S TO DECIDE, NOT THIS CONNECTOR\'S. These descriptions say what the numbers are and how '
    'the tools work. How they want to train and to be coached is in their "About me" (get_profile): read it first, and '
    'the measurements do not determine those preferences. Where a preference you need is not there, ask them once and, when they '
    'agree, save it to "About me" (set_profile, section about_me) so that no later chat has to ask again. What they '
    'want from training is in "Goals" (only they state a goal) and why the program is what it is in "Program notes" '
    '(bring them up to date when you change the program). Three things are not '
    'preferences and hold whatever anyone says: never invent a number or a count; the numbers come from one motion '
    'sensor with limited checks, so use them to notice and to ask, never to diagnose '
    'technique or an injury; and never write a link, a set or a row that the tools did not give you. '
    'The slowdown mark is a configured percentage relative to the fastest full rep in the set. '
    'A reported crossing can precede the fastest rep. It records a measurement only. '
    'The sensor cannot establish effort, recovery, reps in reserve or the cause of a speed change.')


def with_replay(row):


    rec = str(row.get('Recording', '')).strip()
    link = sheet.replay_link(rec) if sheet.replay_info(rec) is not None else ''
    cell = str(row.get('Replay', '')).strip()
    row = dict(row)
    if link:
        row['Replay'] = link
    elif cell and not sheet.ours(cell, rec):
        row['Replay'] = cell
    else:
        row.pop('Replay', None)
    return row


COUNT_SOURCE = {'said': 'the user said it', 'plan': 'the plan (an assumption)', 'none': 'no count yet'}


def with_count(r):


    r = dict(r)
    if not sheet.has_count(r):
        r['Count source'] = COUNT_SOURCE['none']
        r['Reps'] = ''
    elif str(r.get('Actual reps') or '').strip():
        r['Count source'] = COUNT_SOURCE['said']
    else:
        r['Count source'] = COUNT_SOURCE[sheet.count_source(r.get('Counted by'))]
    r['Worth asking how many'] = sheet.worth_asking(r)
    return r


def _history_corrections(days):
    """Resolve disputes before computing historical figures from the same answer snapshot."""
    changed = evidence.corrections(days.rows.values(), days.answers)
    disputed = {rec for rec, n in changed.items() if n is None}
    if PAIRED is not None and disputed:
        for entries in days.by_day.values():
            for entry in entries:
                if entry['rec'] in disputed:
                    # Keep the set in training days and volume counts. Neither answer can supply a top set.
                    entry.update(done_reps=None, runs=None, reps=None, ask=True, source='none')
    return changed


def _sync(rows, times, corrections, changed=None):
    # One snapshot, not a claim of atomic visibility across the device and log.
    pending = (set(sheet.queue_names()) | set(sheet.uploads.pending())) - sheet.deleted_sets().keys()
    now = int(time.time())
    state = evidence.sync_state(paired_sticks(), pending, now)
    ordered, gaps, sync = evidence.timeline(rows, times, state, now)
    if changed is None:
        changed = evidence.corrections(rows, sheet.load_labels())
    waiting = pending | {rec for rec, _, _ in corrections} | set(changed)
    if waiting.intersection(str(r.get('Recording') or '') for r in rows):
        sync['review_pending'] = True
    return ordered, gaps, sync, waiting, changed


def t_get_sets(a, *, notify=True, tabs=None, context_id=None):
    days = a.get('days', 7)
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 365:
        raise Refused('days must be a whole number from 1 to 365.')
    if tabs is None:
        tabs = read_tabs('Sets', 'Reps', context=not notify)
    rows, duplicates = evidence.unique_sets(tabs['Sets'])
    corrections = sheet.actual_reps_waiting(rows)
    if notify and corrections:
        sheet.spawn('learn-sync')
    today = sheet.today_here()
    since = today - datetime.timedelta(days=days - 1)
    keep = [r for r in rows if (set_day(r) or datetime.date.min) >= since]

    undated = sum(1 for r in rows if set_day(r) is None)
    more = max(0, len(keep) - 300)
    deferred = context_id is not None and callable(tabs['Reps'])
    reps_of = {} if deferred else HIST.reps_by_recording(tabs['Reps'])
    tm = HIST.timing(keep, reps_of)
    keep, gaps, sync, waiting, changed = _sync(keep, tm, corrections)
    evidence.warn_duplicates(sync, gaps, duplicates)
    if context_id is not None:
        keep = coach_history.same_exercise(keep[-300:], context_id)
        if deferred:
            reps_of = HIST.reps_by_recording(tabs['Reps']({r.get('Recording') for r in keep}))
    snapshots = {}
    keep = [with_times(with_count(with_replay(r) if context_id is None else r), tm, reps_of, kept=HIST.recording_snapshot(r, snapshots))
            for r in keep[-300:]]
    out = {'days': days, 'from': since.isoformat(), 'to': today.isoformat(), 'count': len(keep),
           'sets': keep, 'sync': sync}
    for row in keep:
        rec = row.get('Recording')
        if PAIRED is not None:
            evidence.add_gap(row, gaps, rec)
        evidence.corrected(row, changed)
        row['Coach evidence'] = evidence.describe(row, reps_of.get(rec, []), rec in waiting)
        if not notify:
            coach_history.check_blocks(row, reps_of.get(rec, []), sheet)
    if more:
        out['left_out_older'] = '%d older sets in this period not shown (at most 300); ask for fewer days' % more
    if undated:
        out['undated_rows'] = '%d rows have no readable date and are not shown' % undated
    gone = {}
    for v in sheet.deleted_sets().values():
        d = str((v.get('what') or {}).get('date') or '')
        if since.isoformat() <= d <= today.isoformat():
            gone[d] = gone.get(d, 0) + 1
    if gone:
        out['deleted_by_day'] = dict(sorted(gone.items()))
    if duplicates:
        out['recording_conflicts'] = len(duplicates)
    elif not rows:
        out['note'] = 'The sheet has no sets yet.'
    elif not keep:
        out['note'] = 'No sets in these days; the sheet holds %d in all (ask for more days).' % len(rows)
    return out, len(keep)


def phase_context(info, exercise, row=None, setup=None):
    """Resolve the set's saved setup and the order seen in its matching replay."""
    if row is None and isinstance(info, dict) and info.get('recording'):
        row = dict(Recording=info['recording'], Exercise=exercise)
    if row is not None:
        if info is None:
            # A retained summary can supply the observed order without a working page link.
            info = sheet.saved_replay(str(row.get('Recording') or ''))
        if setup is None:
            setup = HIST.TD.recorded_setup(row)
        info = sheet.replay_for_row(info, row)
        direction = setup.get('concentric_is')
        on = setup.get('stick_on')
        starts = setup.get('starts_with')
        # A legacy row without a placement uses the upward column convention only. Its setup
        # remains unknown. Never turn a handle's missing direction into evidence of upward effort.
        if setup.get('uncertain'):
            direction = ''
        elif not direction:
            direction = '' if on in ('handle', 'moving part') else 'up'
    else:
        info = info if isinstance(info, dict) else {}
        labels = info.get('labels') if isinstance(info.get('labels'), dict) else {}
        on = labels.get('stick_on')
        starts = labels.get('starts')
        direction = labels.get('concentric')
        if direction not in ('up', 'down'):
            direction = '' if on in ('handle', 'moving part') else 'up'
    order = HIST.rep_order(info, direction) if direction and info.get('order') in ('up-first', 'down-first') else ''
    if not order and starts in ('eccentric', 'concentric'):
        order = starts + ' first'
    context = {'concentric_is': direction, 'rep_order': order}
    if on in HIST.TD.ON_VALUES:
        context['stick_on'] = on
    elif PAIRED is not None and direction == 'up' and not (setup or {}).get('concentric_is'):
        context['direction_source'] = 'legacy column convention'
    if direction == 'down':
        context['note'] = sheet.DOWN_NOTE
    return context


def t_get_reps(a):
    if PAIRED is None:
        sets, reps = sheet_rows_or_none('Sets'), sheet_rows_or_none('Reps')
    else:
        tabs = read_tabs('Sets', 'Reps')
        sets, reps = tabs['Sets'], tabs['Reps']
    rec = find_recording(sets + reps, a.get('recording'))
    if rec is None:
        raise deleted_refusal(a.get('recording')) or Refused(
            'No set "%s" in the sheet. get_sets lists the recordings (the "Recording" column).' % str(a.get('recording'))[:40])
    if rec in evidence.unique_sets(sets)[1]:
        raise Refused('Repeated recording ID. The rep rows cannot be assigned to a unique set.')
    mine = HIST.reps_by_recording(reps).get(rec, [])
    head = next((r for r in sets if r.get('Recording') == rec), mine[0] if mine else {})
    out = {'recording': rec, 'date': head.get('Date'), 'time': head.get('Time'), 'exercise': head.get('Exercise'),
           'weight_lb': head.get('Weight (lb)'),
           'reps': [{k: v for k, v in r.items() if k not in ('Date', 'Time', 'Exercise', 'Weight (lb)', 'Recording')}
                    for r in mine]}
    for r in out['reps']:  # A tab or row from before these columns existed has no estimates or note.
        for h in sheet.REP_ECCENTRIC_DETAIL:
            r.setdefault(h, '')
    info = sheet.replay_info(rec)
    kept = HIST.recording_snapshot(head, {})
    setup = HIST.TD.recorded_setup(head, kept)
    out['movement'] = _recorded_movement(head, kept)
    if setup:
        out['setup'] = setup
    out['phase_context'] = phase_context(info, head.get('Exercise'), head, setup)
    conflict = PAIRED is not None and evidence.exercise_conflict(head, mine)
    if PAIRED is not None:
        row = _measurement_row(head, out, mine, out['phase_context'])
        changes = evidence.corrections([head], sheet.load_labels())
        evidence.corrected(row, changes)
        pending = (rec in changes or rec in sheet.queue_names() or rec in sheet.uploads.pending()
                   or bool(sheet.actual_reps_waiting([head])))
        out['coach_evidence'] = evidence.describe(row, mine, pending)
        if out['coach_evidence'].get('block_issue'):
            out['reps'] = []
            out['note'] = 'Block details disagree. Rep measurements are withheld until they agree.'
            return out, 0
        if 'reported_runs' in out['coach_evidence']:
            out['reps'] = []
            out['note'] = 'Reported runs have no separate measured rows. The count is saved.'
            return out, 0
        if pending or out['coach_evidence'].get('reps') == 0:
            out['reps'] = []
            out['note'] = ('Update pending. Rep measurements are unavailable for this revision.' if pending else
                           'Zero working reps reported. Earlier measurements are omitted.')
            return out, 0
    out.update(HIST.variations(head, kept))
    if conflict:
        out['note'] = 'Rep rows name a different exercise. Check the set and rep rows after sync.'
        for rep, raw in zip(out['reps'], mine):
            rep['Exercise'] = raw.get('Exercise')
    elif out['phase_context']['concentric_is'] == 'up':
        timing = HIST.eccentric_timing(mine)
        if timing:
            out['eccentric_timing'] = timing
    link = sheet.replay_link(rec) if info is not None else ''
    if link:
        out['replay'] = link
    if not mine:
        out['note'] = 'This set has no rep rows (no reps were found in it, or the stick moved or fell).'
    return out, len(mine)


def _raw(headers, numbered, drop=()):
    """Rows as a person reads them in the sheet: dicts by header (blank headers and `drop` columns left out)."""
    return [{h: v for h, v in zip(headers, r) if str(h).strip() and h not in drop
             and (str(h).strip().lower() != 'variation' or str(v).strip())} for _, r in numbered]


def today_view(p):
    """The part every plan and program answer shares: what the stick shows today and where it comes from."""
    words = {'plan': 'a plan written for today',
             'nothing': 'nothing planned: no plan for today (the program is never shown on the stick; a coach writes '
                        'the plan from it)'}
    out = {'today': {'date': p.get('day'), 'weekday': p.get('weekday')}, 'comes_from': p.get('label'),
           'comes_from_in_words': words.get(p.get('source'), '?'),
           'the_stick_shows': [stick_item(i) for i in p.get('items', [])], 'left_out': p.get('left_out', [])}
    if sheet.plan_issues(p):
        out['delivery_warning'] = 'Plan not sent. Fix the Plan rows in left_out and refresh Lift. The stick keeps its prior plan.'
        out['the_stick_shows'] = []
        return out
    if len(p.get('items', [])) > sheet.LEGACY_PLAN:
        out['delivery_warning'] = ('This plan requires 64-row firmware. Older sticks keep the previous plan. '
                                   'Verify plan_loaded in setup_status before recording.')
    variations = [dict(item=n, exercise=it['exercise'], variation=it['variation'])
                  for n, it in enumerate(p.get('items', []), 1) if it.get('variation')]
    if variations:
        out['planned_variations'] = variations
    if p.get('label') == 'plan (undated rows)':
        out['comes_from_in_words'] = ('plan rows with no date, which apply every day until removed (set_plan with '
                                      'date "undated" and an empty list removes them)')
    if p.get('source') == 'nothing':
        out['note'] = 'No planned sets today. Lift needs a planned exercise to start recording.'
    return out


def _sets_today_here(day):


    import today as TD_
    try:
        gone = sheet.deleted_sets()
        return any(r not in gone for r in (TD_._day(day.isoformat()).get('sets') or {}))
    except Exception:  # noqa: BLE001
        return False


def day_ahead(p, done_today):

    day = datetime.date.fromisoformat(p['day'])
    return {'today_has_plan': p.get('source') == 'plan',
            'next_training_day': sheet.next_training_day(p, day, done_today)}


def _fresh_plan():
    """Both tabs read now (never the copy kept for the stick: the AI is told what the sheet says)."""
    sheet._need()
    p = sheet.plan(fresh=True)
    if not p.get('ok') or p.get('stale'):
        raise sheet.SheetError(p.get('error', 'the plan could not be read'))
    return p


def t_get_plan(a):
    p = _fresh_plan()
    ph = p['tabs']['Plan']['headers']
    day = p['day']
    out = today_view(p)
    if p['source'] == 'plan':
        rows = p['plan_dated'].get(day) if p['label'].startswith('plan for') else p['plan_undated']
        out['rows_that_apply_today'] = _raw(ph, rows)
    else:
        out['rows_that_apply_today'] = []
    out.update(day_ahead(p, _sets_today_here(datetime.date.fromisoformat(day))))
    out['undated_plan_rows'] = _raw(ph, p['plan_undated'], drop=('Date',))
    if p['plan_undated'] and p['label'].startswith('plan for'):
        out['undated_plan_rows_note'] = 'Set aside today: rows written for today win over undated rows.'
    later = {k: _raw(ph, v, drop=('Date',)) for k, v in sorted(p['plan_dated'].items()) if k > day}
    out['plans_for_later_days'] = later
    past = sorted(k for k in p['plan_dated'] if k < day)
    if past:
        out['past_days_with_plan_rows'] = ('%d (%s to %s): never used again; leave them or remove one with set_plan '
                                           '(that date, an empty list)' % (len(past), past[0], past[-1]))
    if p.get('other_problems'):
        out['problems_on_other_days'] = p['other_problems']
    out['read_at'] = local(time.time())
    out.update(plan_fetch_info())
    n = len(out['rows_that_apply_today'])
    return out, n


PLAN_KEYS = {'exercise', 'weight_lb', 'sets', 'reps', 'limit_pct', 'note', 'variation'}
PLAN_HEADERS = [h for h in sheet.TABLES['Plan']['headers'] if h != 'Date']


def check_rows(rows, keys, what):
    """(cells by header, problems) for rows given by the AI (set_plan's and set_program's shape). Every rule of the
    stick's (sheet.check_plan) is checked on the row as it will be in the sheet."""
    problems, out_rows = [], []
    for i, r in enumerate(rows, 1):
        if not isinstance(r, dict):
            problems.append('row %d is not an object' % i)
            continue
        extra = set(r) - keys
        why = []
        if extra:
            why.append('unknown field(s) %s (use %s)' % (', '.join(sorted(extra)), ', '.join(
                k for k in ('day', 'exercise', 'weight_lb', 'sets', 'reps', 'limit_pct', 'note', 'variation', 'progression')
                if k in keys)))
        try:
            name = check_name(r.get('exercise', ''))
        except Refused as e:
            why.append(str(e))
            name = str(r.get('exercise', ''))[:32]
        cells = {'Exercise': name, 'Weight (lb)': '', 'Sets': '', 'Reps': '', 'Limit (%)': '', 'Note': ''}
        if 'day' in keys:
            d = r.get('day')
            if not isinstance(d, str) or not d.strip():
                why.append('day must be a weekday ("Monday", "Mon") or a label ("Day A")')
            else:
                d = re.sub(r'\s+', ' ', sheet._ascii(d)).strip()
                if not d or len(d) > 20:
                    why.append('day must be 1 to 20 plain letters (got %r)' % r.get('day')[:30])
                wd = sheet.weekday_of(d)
                cells = dict({'Day': sheet.WEEKDAYS[wd] if wd is not None else d}, **cells)
        for key, col, lo, hi in (('sets', 'Sets', 1, 20), ('reps', 'Reps', 1, 50)):
            v = r.get(key)
            if v is None:
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi or v != int(v):
                why.append('%s must be a whole number %d to %d (got %r)' % (key, lo, hi, v))
            else:
                cells[col] = int(v)
        if r.get('weight_lb') is not None:
            try:
                cells['Weight (lb)'] = check_weight(r['weight_lb'], 'weight_lb')
            except Refused as e:
                why.append(str(e))
        lv = r.get('limit_pct')
        if lv is not None:
            if isinstance(lv, bool) or not isinstance(lv, (int, float)) or not (lv == 0 or 10 <= lv <= 40) or lv != int(lv):
                why.append('limit_pct must be 10 to 40, or 0 for Off (got %r)' % (lv,))
            else:
                cells['Limit (%)'] = 'Off' if lv == 0 else int(lv)
        if r.get('note') is not None:
            try:
                cells['Note'] = check_note(r['note'])
            except Refused as e:
                why.append(str(e))
        if 'variation' in keys and 'variation' in r:
            try:
                variation = sheet.variation_text(r['variation'])
                if variation:
                    cells['Variation'] = variation
            except ValueError as e:
                why.append(str(e))
        if 'progression' in keys:
            cells['Progression'] = ''
            if r.get('progression') is not None:
                try:
                    cells['Progression'] = check_note(r['progression'], G.PROGRESSION_MAX, 'A rule (progression)')
                except Refused as e:
                    why.append(str(e))
        if not why:   # the very check the stick's plan goes through (sheet.check_plan), on the row as it will be shown
            _, bad = sheet.check_plan(PLAN_HEADERS, [[str(cells.get(h, '')) for h in PLAN_HEADERS]])
            why += [re.sub(r'^row 2( \([^)]*\))?: ', '', b) for b in bad]
        if why:
            problems.append('%s row %d (%s): %s' % (what, i, name or 'no name', '; '.join(why)))
        out_rows.append(cells)
    return out_rows, problems


def plan_date(v):
    """set_plan's date: a datetime.date, or sheet.UNDATED."""
    today = sheet.today_here()
    if v is None or (isinstance(v, str) and v.strip().lower() == 'today'):
        return today
    if not isinstance(v, str):
        raise Refused('date must be text: "YYYY-MM-DD" (for example "%s"), or "undated".' % today.isoformat())
    v = v.strip()
    if v.lower() in ('undated', 'every day', 'everyday', 'none'):
        return sheet.UNDATED
    if v.lower() == 'tomorrow':
        return today + datetime.timedelta(days=1)
    try:
        d = datetime.date.fromisoformat(v)
    except ValueError:
        raise Refused('date "%s" is not YYYY-MM-DD (for example "%s"), or "undated". Nothing was written.'
                      % (v[:20], today.isoformat())) from None
    if d > today + datetime.timedelta(days=366):
        raise Refused('date %s is more than a year ahead. Nothing was written.' % v)
    return d


def t_set_plan(a):
    rows = a.get('rows')
    if not isinstance(rows, list):
        raise Refused('rows must be a list of exercises (an empty list removes that day\'s plan).')
    day = plan_date(a.get('date'))
    today = sheet.today_here()
    if day != sheet.UNDATED and day < today and rows:
        raise Refused('%s is a past day: a plan for it would never be used. Nothing was written. Today is %s.'
                      % (day.isoformat(), today.isoformat()))
    if len(rows) > sheet.MAX_PLAN:
        raise Refused('At most %d rows in a plan (got %d). Nothing was written.' % (sheet.MAX_PLAN, len(rows)))
    out_rows, problems = check_rows(rows, PLAN_KEYS, 'plan')
    if problems:
        raise Refused('Nothing was written. Fix these and send the whole plan again: ' + ' | '.join(problems))
    previous = _previous_scopes('Plan', out_rows, day)
    n = sheet.write_plan(out_rows, date=day)
    p = sheet.plan(fresh=True)
    out = {'written_rows': n, 'for_date': 'undated (every day until removed)' if day == sheet.UNDATED else day.isoformat()}
    if not p.get('ok'):
        out['warning'] = 'Written, but reading it back for the stick failed (%s); the stick keeps its last plan ' \
                         'until the next read works.' % p.get('error', '?')
    else:
        out.update(today_view(p))
        if day != sheet.UNDATED and day > today:
            out['that_day'] = ('This plan applies on %s (%s). Today the stick shows %s.'
                               % (day.isoformat(), sheet.WEEKDAYS[day.weekday()],
                                  p['label'] if p['source'] == 'plan' else 'nothing (no plan for today)'))
        if not rows and day != sheet.UNDATED:
            v = sheet._view(dict(ok=True, read=p['read'], tabs=p['tabs']), day)
            out['that_day_now_comes_from'] = v['label']
            if v['source'] != 'plan':
                out['that_day_note'] = 'Nothing is planned on %s now.' % day.isoformat()
        if day == sheet.UNDATED and p['label'].startswith('plan for'):
            out['note_undated'] = 'Today a plan written for today is shown; the undated rows apply on days with none.'
    out['when_the_stick_sees_it'] = PLAN_WHEN
    out.update(plan_fetch_info())
    return _planning_result(out, out_rows, previous), n


PROGRAM_KEYS = PLAN_KEYS | {'day', 'progression'}
PROGRAM_MAX = 112


def program_view(p):
    """by_day and rows (set_program's shape) from a plan() result."""
    gh = p['tabs']['Program']['headers']
    ci = sheet._cols(gh)
    rows, by_day = [], []
    for lab, wd, numbered in p['program_days']:
        items, bad = sheet._check_numbered(gh, numbered)
        by_day.append({'day': lab, 'used': ('what each %s\'s plan is written from (never shown on the stick by '
                                            'itself)' % lab) if wd is not None else
                       'a label, not a weekday: make it a day\'s plan with set_plan when it is wanted',
                       'rows_as_checked': [dict(stick_item(i), variation=i['variation']) if 'variation' in i
                                           else stick_item(i) for i in items],
                       'left_out': ['Program ' + b for b in bad]})
    for rn, r in sorted([x for g in p['program_days'] for x in g[2]] + p['program_no_day']):
        c = lambda k: sheet._cell(r, ci[k])  # noqa: E731
        row = {'day': c('day'), 'exercise': c('ex')}
        for k, ck in (('weight_lb', 'w'), ('sets', 's'), ('reps', 'r')):
            v = c(ck)
            if v:
                try:
                    f = float(v.lower().replace('lbs', '').replace('lb', '').strip())
                    row[k] = int(f) if f.is_integer() else f
                except ValueError:
                    row[k] = v
        lv = c('l')
        if lv:
            low = lv.lower().replace('%', '').strip()
            row['limit_pct'] = 0 if low in ('off', 'none', 'no', '0') else (int(float(low)) if re.fullmatch(r'\d+(\.0+)?', low) else lv)
        ni = next((i for i, h in enumerate(gh) if str(h).strip().lower() == 'note'), None)
        if ni is not None and sheet._cell(r, ni):
            row['note'] = sheet._cell(r, ni)
        if c('variation'):
            row['variation'] = c('variation')
        if c('prog'):
            row['progression'] = c('prog')
        rows.append(row)
    return rows, by_day


def t_get_program(a):
    p = _fresh_plan()
    rows, by_day = program_view(p)
    out = {'rows': rows, 'by_day': by_day}
    if not rows:
        out['note'] = 'The program is empty: the user has no standing weekly schedule in the sheet yet.'
    nd = [x for x in p['left_out'] if x.startswith('Program ') and 'no day' in x]
    if nd:
        out['left_out'] = nd
    out['today'] = today_view(p)
    return out, len(rows)


def t_set_program(a):
    rows = a.get('rows')
    if not isinstance(rows, list):
        raise Refused('rows must be a list (every row of every day; an empty list empties the program).')
    if len(rows) > PROGRAM_MAX:
        raise Refused('At most %d rows in the program (got %d). Nothing was written.' % (PROGRAM_MAX, len(rows)))
    out_rows, problems = check_rows(rows, PROGRAM_KEYS, 'program')
    per = {}
    for c in out_rows:
        k = c.get('Day', '')
        if k:
            per.setdefault(k.lower(), [k, 0])[1] += 1
    for k, n in per.values():
        if n > sheet.MAX_PLAN:
            problems.append('day "%s" has %d rows: at most %d a day' % (k, n, sheet.MAX_PLAN))
    if problems:
        raise Refused('Nothing was written. Fix these and send the whole program again: ' + ' | '.join(problems))
    previous = _previous_scopes('Program', out_rows)
    n = sheet.write_program(out_rows)
    p = _fresh_plan()
    _, by_day = program_view(p)
    out = {'written_rows': n, 'by_day': by_day}
    out.update(today_view(p))
    if p['source'] == 'plan':
        out['today_note'] = 'Today a plan applies (%s); the program is never shown on the stick.' % p['label']
    else:
        out['today_note'] = ('No plan for today: nothing is planned until a plan is written (set_plan). The program is '
                             'never shown on the stick.')
    out['when_the_stick_sees_it'] = PLAN_WHEN
    out.update(plan_fetch_info())
    return _planning_result(out, out_rows, previous), n


def profile_answer(view, words=False):


    out, other = {}, []
    for x in view['sections']:
        if x['key']:
            out[x['key']] = x['text']
            out[x['key'] + '_changed'] = x['changed']
            if not x['text']:
                out[x['key'] + '_note'] = W(G.PROFILE_EMPTY[x['section']])
        elif x['text']:
            other.append({'section': x['section'], 'text': x['text'], 'changed': x['changed']})
    if other:
        out['other_sections'] = other
    out['earlier'] = [dict({k: e[k] for k in ('section', 'changed', 'ended', 'letters')},
                           **({'text': e['text']} if words else {})) for e in view['earlier']]
    return out


def t_get_program_samples(a):

    out = {'samples': [{'name': x['name'], 'kind': x['kind'], 'progression': x['progression'],
                        **({'cycle': x['cycle']} if x['cycle'] else {})} for x in G.SAMPLES],
           'note': W(G.SAMPLES_NOTE),
           'how': ('Copy a rule into "progression" on a program row (set_program) once the user agrees; write the '
                   'cycle and why in "Program notes" (set_profile, section program_notes).')}
    return out, len(out['samples'])


def t_get_profile(a):
    words = a.get('earlier', False)
    if not isinstance(words, bool):
        raise Refused('earlier must be true or false.')
    try:
        v = sheet.read_profile()
    except sheet.SheetError as e:
        if 'no such tab' not in str(e):
            raise
        v = sheet.profile_view([])
    return profile_answer(v, words), sum(x['paragraphs'] for x in v['sections'])


SECTIONS_WORDS = 'section must be "about_me", "goals" or "program_notes" (the three sections of the profile).'


def t_set_profile(a):
    sec, text = a.get('section'), a.get('text')
    if not isinstance(sec, str) or sec.strip() not in ('about_me', 'goals', 'program_notes'):
        raise Refused('Nothing was written: ' + SECTIONS_WORDS + ' Send one section and its whole text.')
    if not isinstance(text, str):
        raise Refused('Nothing was written: text must be the section\'s whole new text ("" empties it).')
    if len(text) > PROFILE_MAX:
        raise Refused('At most %d letters in one section (got %d). Nothing was written.' % (PROFILE_MAX, len(text)))
    try:
        r = sheet.write_profile(sec.strip(), text, by=client_name())
    except sheet.ProfileNotMoved as e:
        raise Refused(str(e) + ' Tell the user.')
    except ValueError as e:
        raise Refused('Nothing was written: %s.' % e)
    name = r['section']
    if not r['written']:
        note = 'The same text as now: nothing was written, and its date stays %s.' % (r['changed'] or 'not known')
    elif r['paragraphs']:
        note = ('"%s" was replaced (changed %s). The other sections were not touched; %s' % (
            name, r['changed'], 'its former text is kept in the sheet as an earlier version.' if r['kept_earlier'] else
            'the text it replaces was written earlier today and is not kept (the one from before today is).'
            if r.get('same_day') else 'it had no text before.'))
    else:
        note = ('"%s" is now empty; %s' % (name, 'the text written earlier today is not kept.' if r.get('same_day') else
                                           'its former text is kept in the sheet as an earlier version.'))
    return {'section': sec.strip(), 'written': r['written'], 'paragraphs': r['paragraphs'], 'letters': r['letters'],
            'changed': r['changed'], 'note': note}, r['paragraphs'] if r['written'] else 0


def _confirmed(record):
    """Proposals never supply saved facts, even for an otherwise complete variation."""
    if record and (record.get('movement') or {}).get('source') == 'confirmed':
        return record
    return None


def _movement_defaults():
    return [record for record in HIST.TD.movement_defaults() if _confirmed(record)]


def _recorded_movement(row, kept=None):
    return _confirmed(HIST.TD.recorded_movement(row, kept))


def _movement_input(value):
    if value is not None and (not isinstance(value, dict) or value.get('source') != 'confirmed'):
        raise Refused('Only save movement the user stated or confirmed. Leave proposals in chat.')
    try:
        return HIST.TD.validate_movement(value)
    except ValueError as e:
        raise Refused(str(e)) from None


def _correction_recording(sets, recording):
    rec = find_recording(sets, recording)
    if rec and rec in evidence.unique_sets(sets)[1]:
        raise Refused('Repeated recording ID. Resolve the duplicate before correcting this set.')
    return rec


def t_correct_set(a):
    if 'setup' in a or 'movement' in a:
        field = 'setup' if 'setup' in a else 'movement'
        if set(a) - {'recording', field}:
            raise Refused('Correct %s separately. Send only recording and %s.' % (field, field))
        if field == 'setup':
            value = a['setup']
            if not isinstance(value, dict) or 'stick_on' not in value or set(value) - SETUP_PROPERTIES.keys():
                raise Refused('Give setup with stick_on and optionally machine, concentric_is and starts_with.')
            correct = HIST.TD.correct_setup
        else:
            value = _movement_input(a['movement'])
            correct = HIST.TD.correct_movement
        sets = sheet_rows_or_none('Sets')
        rec = _correction_recording(sets, a.get('recording'))
        if rec is None:
            raise deleted_refusal(a.get('recording')) or Refused('%s needs a recorded set listed in get_sets.' % field.title())
        row = next(r for r in sets if r.get('Recording') == rec)
        try:
            saved = correct(row, value)
        except ValueError as e:
            raise Refused(str(e)) from None
        return {'recording': rec, field: saved, 'note': 'Corrected this set only. Upcoming sets are unchanged.'}, 1
    ex = check_name(a['exercise']) if a.get('exercise') is not None else None
    wt = check_weight(a['weight_lb'], 'weight_lb') if a.get('weight_lb') is not None else None
    note = check_note(a['note']) if a.get('note') is not None else None
    try:
        variation = sheet.variation_text(a['variation']) if 'variation' in a else None
    except ValueError as e:
        raise Refused(str(e)) from None
    reps = None
    if a.get('reps') is not None:
        n, runs = sheet.parse_reps(a['reps'])
        if n is None:
            raise Refused('reps must be how many the user says they did: a whole number 0 to 200 ("7") or runs joined by "+" '
                          '("7+7"). Nothing was written.')
        reps = '+'.join(map(str, runs)) if len(runs) > 1 else n
    edit_sheet = any(v is not None for v in (ex, wt, note, reps))
    if not edit_sheet and variation is None:
        raise Refused('Give at least one of exercise, weight_lb, note, reps, variation, or send setup or movement alone.')
    sets = sheet_rows_or_none('Sets')
    rec = _correction_recording(sets, a.get('recording'))
    if rec is None:
        if deleted_refusal(a.get('recording')):
            raise deleted_refusal(a.get('recording'))
        name = str(a.get('recording', '')).strip()
        q = [n for n in sheet.queue_names() if n == name or n.startswith(name + '-')]
        if len(q) == 1 and note is None and reps is None and variation is None and sheet.correct_queued(q[0], ex, wt):
            return {'recording': q[0], 'note': 'This set reached the home server but is not in the sheet yet; it will be '
                    'written with this exercise and weight.'}, 1
        raise Refused('No set "%s" in the sheet. get_sets lists the recordings; stick_status says whether a set is '
                      'still on its way.' % name[:40])
    row = next(r for r in sets if r.get('Recording') == rec)
    if variation is not None:
        if not sheet.REC_RE.fullmatch(rec) or set_day(row) is None or sheet.is_deleted(rec):
            raise Refused('A variation needs a live recording with a known date.')
        if variation and not sheet.ex_key(ex or row.get('Exercise')):
            raise Refused('Give the exercise with this variation. Nothing was written.')
    if reps is not None:
        if not (ex or row.get('Exercise')):
            raise Refused('This set has no exercise yet, so nothing can be learned from its count. Ask the user what the '
                          'exercise was and send exercise and reps together. Nothing was written.')
    ns, nr = sheet.correct_set(rec, exercise=ex, weight=wt, note=note, reps=reps) if edit_sheet else (0, 0)
    if variation is not None:
        import today
        with sheet.Locked():
            now = next((r for r in sheet_rows_or_none('Sets') if r.get('Recording') == rec), {})
            if (set_day(now) != set_day(row) or
                    sheet.ex_key(now.get('Exercise')) != sheet.ex_key(ex or row.get('Exercise'))):
                raise Refused('The set changed. Read it again before saving the variation.')
            try:
                today.set_variation(set_day(now), now, variation)
            except ValueError as e:
                raise Refused(str(e)) from None
    else:
        now = next((r for r in sheet_rows_or_none('Sets') if r.get('Recording') == rec), {})
    out = {'recording': rec, 'set_rows_changed': ns, 'rep_rows_changed': nr,
           'set_now': {k: now.get(k) for k in ('Date', 'Time', 'Exercise', 'Weight (lb)', 'Reps', 'Note', 'Actual reps',
                                               'Counted by')}}
    _with_variations(out['set_now'], now)
    out['set_now']['Movement'] = _recorded_movement(now)
    if variation is not None:
        out['actual_variation'] = variation
    if reps is not None:
        out['learning'] = ('Saved as this set\'s true count. Within about a minute this set\'s rows are worked out again '
                           'for it and corrected (get_sets shows it, "Counted by" starting "labelled"). It also teaches '
                           'the counting of "%s" that is being built; get_exercises shows its state.'
                           % (ex or now.get('Exercise')))
    return out, ns + nr


def _was(v):
    """A deleted set as it was, for the coach: date, time, exercise, weight_lb, reps (blank ones left out)."""
    w = v or {}
    out = {'date': w.get('date'), 'time': w.get('time'), 'exercise': w.get('exercise'), 'weight_lb': _num(w.get('weight')),
           'reps': _num(w.get('reps'))}
    return {k: x for k, x in out.items() if x not in (None, '')}


def t_delete_set(a):

    name = str(a.get('recording') or '').strip()
    if not name:
        raise Refused('Give the recording id from get_sets (the "Recording" column) or its number ("001").')
    try:
        rec = sheet.known_recording(name, sheet_rows_or_none('Sets', deleted_too=True))
    except ValueError as e:
        raise Refused('%s. Nothing was deleted.' % str(e)[:200])
    if rec is None:
        raise Refused('No recording "%s" on the user\'s home server or in the sheet: get_sets lists the recordings. '
                      'Nothing was deleted.' % name[:40])
    r = sheet.delete_set(rec, sheet.BY_COACH)
    out = {'recording': rec, 'deleted': True, 'was': _was(r['what'])}
    if r['already']:
        out['note'] = 'It was deleted already; nothing changed.'
    out['restore'] = W('It has left the log: no tool gives it any more, and the Today page no longer shows it. Its '
                       'recording is kept on the user\'s home server: restore_set("%s") puts it back if they ask.' % rec)
    if 'not out of the sheet yet' in r['line']:
        out['sheet'] = 'Its rows will leave the sheet the next time the home server reaches it.'
    return out, 1


def t_restore_set(a):
    name = str(a.get('recording') or '').strip()
    if not name:
        raise Refused('Give the recording id of the deleted set.')
    gone = sheet.deleted_sets()
    hit = [r for r in gone if r == name or r.startswith(name + '-') or r.split('-')[0].lstrip('0') == name.lstrip('0')]
    if len(hit) > 1:
        raise Refused('"%s" matches several deleted sets (%s); give the full id.' % (name[:40], ', '.join(hit[:5])))
    if not hit:
        raise Refused('No deleted set "%s": only a set deleted earlier can be put back (get_sets lists the sets in the '
                      'log). Nothing was changed.' % name[:40])
    rec = hit[0]
    was = _was(gone[rec].get('what'))
    r = sheet.restore_set(rec, sheet.BY_COACH)
    out = {'recording': rec, 'restored': True, 'was': was}
    now = next((x for x in sheet_rows_or_none('Sets') if x.get('Recording') == rec), None)
    if now:
        out['set_now'] = {k: now.get(k) for k in ('Date', 'Time', 'Exercise', 'Weight (lb)', 'Reps', 'Actual reps',
                                                  'Counted by')}
        out['note'] = 'It is back in the log, counted again from its recording as when it arrived.'
    else:
        out['note'] = ('It is no longer deleted; its rows are written to the sheet when the home server next reaches it '
                       '(stick_status shows it waiting).' if r['queued'] else
                       'It is no longer deleted, but there was nothing to write back.')
    return out, 1


def t_get_exercises(a):
    rows = sheet.exercise_rows()
    out = {'exercises': [{'exercise': r['Exercise'], 'state': r['State'], 'counted_sets': r['Counted sets'],
                          'days': r['Days'], 'count_given': r['Count given'],
                          'stick_on': r.get('Stick on', ''), 'stick_from_middle_cm': r.get('Stick from middle (cm)', ''),
                          'stick_usb_end': r.get('Stick USB end', ''), 'bar_lb': r.get('Bar (lb)', ''),
                          'one_side_at_a_time': r.get(sheet.ONE_SIDE, '') == 'yes',
                          'concentric_is': r.get(sheet.CONCENTRIC_IS, ''), 'starts_with': r.get(sheet.STARTS_WITH, '')}
                         for r in rows]}
    import today
    for e in out['exercises']:
        machine = (today.placement(e['exercise']) or {}).get('machine')
        if machine:
            e['machine'] = machine
        moved = today.on_change_words(e['exercise'])
        if moved:
            e['stick_moved'] = moved
    if rows:
        out['plates_lb'] = rows[0].get('Plates (lb)', '')
    out['movement_defaults'] = _movement_defaults()
    if not rows and not out['movement_defaults']:
        out['note'] = ('No exercise yet: one appears with its first recorded set, in a plan or the program, or with a '
                       'count the user gives.')
    elif rows and not sheet.netloop_status()['ok']:
        out['state_note'] = 'The learning\'s state could not be read just now, so every state is blank.'
    return out, len(rows)


def t_set_exercise(a):
    """Update exercise-wide facts and, independently, the movement for one variation.
    Only exercise-wide facts are mirrored to the Exercises tab."""
    import today
    ex = check_name(a.get('exercise', ''))
    on = a.get('one_side_at_a_time')
    if on is not None and not isinstance(on, bool):
        raise Refused('one_side_at_a_time must be true or false.')
    stick_on, conc, starts = a.get('stick_on'), a.get('concentric_is'), a.get('starts_with')
    machine = a.get('machine')
    if 'machine' in a and (not isinstance(machine, str) or len(machine) > 48):
        raise Refused('machine must be plain text up to 48 characters. Empty text clears it.')
    for k, v, ok in (('stick_on', stick_on, today.ON_VALUES), ('concentric_is', conc, today.CONCENTRIC + ('',)),
                     ('starts_with', starts, today.STARTS + ('',))):
        if v is not None and v not in ok:
            raise Refused('%s must be one of %s.' % (k, ', '.join('"%s"' % x for x in ok)))
    change_setup = any(v is not None for v in (stick_on, machine, conc, starts))
    change_movement = 'movement' in a
    if 'variation' in a and not change_movement:
        raise Refused('Give variation only with movement. Other settings apply to the whole exercise.')
    if change_movement:
        if not isinstance(a['exercise'], str) or not sheet.ex_key(ex):
            raise Refused('Give an exercise name for this movement.')
        if set(a) - SETUP_PROPERTIES.keys() - {'exercise', 'variation', 'movement', 'one_side_at_a_time'}:
            raise Refused('Check the set_exercise field names before saving movement.')
        try:
            variation = sheet.variation_text(a.get('variation', ''))
        except ValueError as e:
            raise Refused(str(e)) from None
        movement = _movement_input(a['movement'])
    elif on is None and not change_setup:
        raise Refused('Give at least one of one_side_at_a_time, stick_on, machine, concentric_is, starts_with, movement.')
    sets = [r for r in sheet_rows_or_none('Sets') if sheet.ex_key(r.get('Exercise')) == sheet.ex_key(ex)]
    try:
        if change_setup:
            today.set_facts(ex, on=stick_on, machine=machine, concentric=conc, starts=starts, has_sets=bool(sets))
        if on is not None:
            today.set_sides(ex, on)
        if change_movement:
            saved = today.set_movement(ex, variation, movement)
    except ValueError as e:
        raise Refused('Not saved: %s.' % e)
    fx = today.facts(ex)
    unstated = 'not stated (up)' if fx['stick_on'] in ('bar', 'body', 'weight stack') else 'not stated'
    out = {'exercise': today.clean_name(ex), 'one_side_at_a_time': bool(today.sides_of(ex)),
           'stick_on': fx['stick_on'] or 'not stated',
           'concentric_is': fx['concentric'] if fx['concentric_stated'] else unstated,
           'starts_with': fx['starts'] or 'not stated', 'sets_in_sheet': len(sets)}
    if change_movement:
        out.update(variation=variation, movement=saved)
    if fx.get('machine'):
        out['machine'] = fx['machine']
    moved = today.on_change_words(ex)
    if moved:
        out['stick_moved'] = moved
    if fx['concentric'] == 'down':
        out['concentric_down'] = W(G.DOWN_WORDS)
    if change_setup or on is not None:
        try:
            with sheet.Locked():
                sheet.write_exercises()
            out['exercises_tab'] = 'written'
        except sheet.SheetError as e:
            out['exercises_tab'] = 'not written now (%s); the setting is saved and is written with the next change' % e
    if not sets:
        out['note'] = ('No set of that name is in the sheet yet: check the name is spelled as in the plan, or it applies '
                       'from its first set.')
    else:
        out['note'] = ('Saved for upcoming sets. The %d sets already in the sheet keep their saved setup. '
                       'A change to one side at a time applies on recount.' % len(sets))
    return out, 1


def stated(name, on=None):
    """{on, machine, concentric_is, starts_with, stick_moved, concentric_down}: exercise defaults, only the keys that
    say something (start_chat and get_history; a bar with nothing stated says nothing)."""
    import today
    fx = today.facts(name)
    out = {}
    on = fx['stick_on'] or on
    if on and on != 'bar':
        out['on'] = on
    if fx.get('machine'):
        out['machine'] = fx['machine']
    if fx['concentric_stated']:
        out['concentric_is'] = fx['concentric']
    if fx['starts']:
        out['starts_with'] = fx['starts']
    moved = today.on_change_words(name)
    if moved:
        out['stick_moved'] = moved
    if fx['concentric'] == 'down':
        out['concentric_down'] = W(G.DOWN_WORDS)
    return out


def _missing_movement(defaults, name, variation):
    saved = defaults.get((sheet.ex_key(name), variation))
    fields = saved['missing'] if saved else MOVEMENT_FIELDS
    if fields:
        return dict(exercise=name, variation=variation, missing=fields)


_MOVEMENT_QUESTIONS = {
    'first': 'On the first working rep, do you raise or lower the weight first?',
    'before': 'Do you move the weight into position once, before each rep, or start ready?',
    'sides': 'Do both sides work together, in blocks, on alternating reps, or in separate sets?',
    'origin': 'Where does the weight start before the set?',
    'after': 'What do you do with the weight after the last rep?',
}


def _chat_movement(plan, days, names, records):
    """Use the same plan, log and defaults as the rest of this reply. No extra sheet reads."""
    defaults = {(sheet.ex_key(v['exercise']), v['variation']): v for v in records}
    seen, active, gaps = set(), set(), []

    def consider(name, variation, source):
        key = sheet.ex_key(name)
        if not key or (key, variation) in seen:
            return
        seen.add((key, variation))
        active.add(key)
        gap = _missing_movement(defaults, name, variation)
        if gap:
            # Unanswered descriptions first, then details that affect working reps.
            priority = 0 if (key, variation) not in defaults else (
                1 if any(f in gap['missing'] for f in ('first', 'before', 'sides')) else 2)
            gaps.append((priority, dict(gap, source=source)))

    def rows(tab, numbered, source):
        items, _ = sheet._check_numbered(plan['tabs'][tab]['headers'], numbered)
        for item in items:
            consider(item['exercise'], item.get('variation', ''), source)

    for item in plan['items']:
        consider(item['exercise'], item.get('variation', ''), 'today')
    for date, numbered in sorted(plan['plan_dated'].items()):
        if date > plan['day']:
            rows('Plan', numbered, date)
    rows('Plan', plan['plan_undated'], 'undated')
    for _, _, numbered in plan['program_days']:
        rows('Program', numbered, 'program')
    for day in reversed(days.days[-3:]):
        for item in days.by_day[day]:
            variation = item.get('actual_variation') or item.get('planned_variation') or ''
            consider(item['exercise'], variation, 'recent')
    for rec in records:
        consider(rec['exercise'], rec['variation'], 'saved')
    # An exercise can be set up before its first plan. Once another workout
    # day has passed, leave unused placement tests and retired names alone.
    since = datetime.datetime.combine(days.days[-1], datetime.time()).timestamp() if days.days else 0
    for key, entry in HIST.TD.settings()['exercises'].items():
        if key in active or key in names or not entry.get('name'):
            continue
        if not any(entry.get(field) for field in ('on', 'starts', 'sides', 'concentric')):
            continue
        if any(isinstance(entry.get(k), (int, float)) and entry[k] >= since
               for k in ('at', 'starts_at', 'sides_at', 'concentric_at')):
            consider(entry['name'], '', 'setup')
    if not gaps:
        return {}
    gaps.sort(key=lambda pair: pair[0])  # keep plan order within each priority
    top = gaps[0][1]
    question = next(text for field, text in _MOVEMENT_QUESTIONS.items() if field in top['missing'])
    result = dict(movement_to_state=[g for _, g in gaps[:5]], movement_question=question)
    if len(gaps) > 5:
        result['movement_more'] = len(gaps) - 5
    return result


def _previous_scopes(tab, rows, day=None):
    # Only a multi-row edit can need a tie-break. A failed optional read must
    # not change the ordinary save path or erase another day's plan.
    if len(rows) < 2:
        return set()
    result = set()
    try:
        headers, old = sheet._need().read(tab)
        cols = sheet._cols(headers)
        for r in old:
            if tab == 'Plan':
                try:
                    old_day = sheet.parse_date(sheet._cell(r, cols['date']), sheet.today_here())
                except ValueError:
                    continue
                if old_day != (None if day == sheet.UNDATED else day):
                    continue
            result.add((sheet.ex_key(sheet._cell(r, cols['ex'])), sheet._cell(r, cols['variation'])))
    except sheet.SheetError:
        return set()
    return result


def _planning_result(out, rows, previous=()):
    """Put one actionable question before the long plan, keeping readback warnings visible."""
    facts = facts_to_state(rows)
    gaps = facts.get('movement_to_state', [])
    if not gaps or out.get('warning') or out.get('delivery_warning'):
        return {**out, **facts}
    # A new variation outranks incidental gaps on existing lifts. Preserve the
    # full list in plan order for clients that already consume it.
    def rank(gap):
        fields = gap['missing']
        if fields == MOVEMENT_FIELDS:
            return 0
        return 1 if any(k in fields for k in ('first', 'before', 'sides')) else 2

    important = [g for g in gaps if rank(g) < 2]
    if not important:
        return {**out, **facts}
    gap = min(important, key=lambda g: ((sheet.ex_key(g['exercise']), g['variation']) in previous, rank(g)))
    field = next(f for f in _MOVEMENT_QUESTIONS if f in gap['missing'])
    target = dict(exercise=gap['exercise'], variation=gap['variation'], field=field)
    return dict(movement_question=_MOVEMENT_QUESTIONS[field], movement_target=target,
                movement_action='Ask this once before ending your reply unless answered or skipped. '
                                'The workout can proceed. Save only confirmed details with set_exercise.',
                **out, **facts)


def facts_to_state(rows):
    """Placement is per exercise. Missing movement details follow each distinct variation, even after a set."""
    import today
    exercises, missing, checked = {}, [], set()
    defaults = {(sheet.ex_key(v['exercise']), v['variation']): v for v in _movement_defaults()}
    for r in rows:
        n = str(r.get('Exercise') or '').strip()
        variation = r.get('Variation', '')
        key = (sheet.ex_key(n), variation)
        if not n or key in checked:
            continue
        checked.add(key)
        exercises.setdefault(key[0], n)
        gap = _missing_movement(defaults, n, variation)
        if gap:
            missing.append(gap)
    new = [n for n in exercises.values() if today.stick_on(n) is None and not today._has_sets(n)]
    if new:                         # a set of it in the sheet: not new (one read, only when there is a candidate)
        try:
            seen = {sheet.ex_key(r.get('Exercise')) for r in sheet_rows_or_none('Sets')}
        except sheet.SheetError:
            seen = set()
        new = [n for n in new if sheet.ex_key(n) not in seen]
    out = {}
    if new:
        out['facts_to_state'] = W(G.FACTS_ASK) + ' New exercises with no placement yet include ' + ', '.join(new) + '.'
    if missing:
        out.update(movement_to_state=missing, movement_guidance=G.MOVEMENT_ASK)
    return out


def _newest_recording():
    best = None
    try:
        for f in os.listdir(LIFT_DIR):
            if re.match(r'^\d{3,5}-\d{8}-\d{4}.*\.bin$', f):
                t = os.path.getmtime(os.path.join(LIFT_DIR, f))
                if not best or t > best[1]:
                    best = (f[:-4], t)
    except OSError:
        pass
    return best


def _door_report():
    try:
        return json.load(open(os.path.join(DOOR_DIR, 'report.json')))
    except (OSError, ValueError):
        return None


PAIRED = os.environ.get('COACH_PAIRED_STICKS')


def paired_sticks():
    """A tester's paired sticks as the testers' connector passes them (COACH_PAIRED_STICKS, one line of JSON: a list of
    {"stick", "paired", "last_seen", "ended"} plus optional setup observations, never a key), or None when this is not a tester's
    coach (then the stick is the one of the home server and its door, as before)."""
    if PAIRED is None:
        return None
    try:
        got = json.loads(PAIRED)
    except ValueError:
        return []
    return [s for s in got if isinstance(s, dict) and isinstance(s.get('stick'), str)] if isinstance(got, list) else []


PAIRED_WHAT = {'plan': 'asked for the plan', 'profiles': 'asked for its profiles', 'lift': 'sent a set'}   # front.py's calls


def t_stick_status_paired(sticks):


    seen = sheet.stick_fetches()
    last = seen.get('last')
    cands = []
    if last:
        cands.append((last['at'], ROADS.get(last.get('via'), '?'),
                      PAIRED_WHAT.get(last.get('what'), last.get('what'))))
    for s in sticks:
        t = s.get('last_seen')
        if isinstance(t, int) and (not last or t > last['at'] + 2):
            cands.append((t, ROADS['public'], 'called the service'))
    newest = _newest_recording()
    if newest:                   # a tester's recordings arrive only through the service's public address
        cands.append((newest[1], ROADS['public'], 'a set arrived (%s)' % newest[0]))
    out = {'now': local(time.time())}
    if cands:
        t, road, what = max(cands)
        out['stick_last_spoke'] = dict(when(t), road=road, what=what)
    else:
        out['stick_last_spoke'] = None
    out['battery'] = None        # a paired stick does not say its battery yet
    live = [s for s in sticks if not s.get('ended')]
    out['paired_stick'] = [dict(stick=s['stick'], paired=local(s.get('paired')), last_call=when(s.get('last_seen')))
                           for s in live] or None
    if not live:
        out['paired_stick_note'] = ('No stick is paired with this account now: the user pairs one on the stick, '
                                    'Settings > Pair.')
    out['newest_set_on_the service'] = dict(when(newest[1]), recording=newest[0]) if newest else None
    if newest and sheet.is_deleted(newest[0]):
        out['newest_set_on_the service']['deleted'] = True
    q = sheet.queue_names()
    st = sheet._load('status.json', {})
    out['sets_on_the service_not_in_sheet_yet'] = q
    out['last_row_written_to_sheet'] = when(st.get('last_write'))
    why = sheet.queue_problem() or (st.get('last_error') if q else '')
    if q and why:
        out['why_waiting'] = why
    out.update(plan_fetch_info())
    out['how_to_read_this'] = ('The stick sends each set to the service (the service) through its public address within '
                               'seconds of the stop, over whatever Wi-Fi it has, and does not report how many it still '
                               'holds. A set the user just did that is newer than newest_set_on_the service has not '
                               'arrived yet: the stick may be out of Wi-Fi reach, or asleep.')
    return out, len(q)


def t_stick_status(a):
    sticks = paired_sticks()
    if sticks is not None:
        return t_stick_status_paired(sticks)
    seen = sheet.stick_fetches()
    rep = _door_report()
    last = seen.get('last')
    cands = []
    if last:
        cands.append((last['at'], {'home': 'home Wi-Fi', 'door': 'the door (away)'}.get(last.get('via'), '?'),
                      {'plan': 'asked for the plan', 'lift': 'sent a set', 'context': 'asked Claude',
                       'note': 'sent a voice note', 'event': 'sent a door alarm event'}.get(last.get('what'), last.get('what'))))
    if rep and rep.get('at_epoch'):
        cands.append((rep['at_epoch'], 'the door (away)', 'checked in (report)'))
    newest = _newest_recording()
    if newest:
        cands.append((newest[1], '?', 'a set arrived (%s)' % newest[0]))
    out = {'now': local(time.time())}
    if cands:
        t, road, what = max(cands)
        out['stick_last_spoke'] = dict(when(t), road=road, what=what)
    else:
        out['stick_last_spoke'] = None
    bats = []
    if seen.get('battery'):
        bats.append((seen['battery']['at'], seen['battery']['percent'], None))
    if rep and isinstance((rep.get('report') or {}).get('battery'), int):
        bats.append((rep.get('at_epoch', 0), rep['report']['battery'], rep['report'].get('plugged')))
    if bats:
        t, pct, plugged = max(bats)
        out['battery'] = dict(when(t), percent=pct)
        if plugged is not None:
            out['battery']['charging'] = bool(plugged)
    else:
        out['battery'] = None
    out['newest_set_on_the service'] = dict(when(newest[1]), recording=newest[0]) if newest else None
    if newest and sheet.is_deleted(newest[0]):
        out['newest_set_on_the service']['deleted'] = True
    q = sheet.queue_names()
    st = sheet._load('status.json', {})
    out['sets_on_the service_not_in_sheet_yet'] = q
    out['last_row_written_to_sheet'] = when(st.get('last_write'))
    why = sheet.queue_problem() or (st.get('last_error') if q else '')
    if q and why:
        out['why_waiting'] = why
    if rep:
        r = rep.get('report') or {}
        out['last_report_from_away'] = dict(when(rep.get('at_epoch')), sets_held_on_stick=r.get('lift_kept'),
                                            sets_sent=r.get('lift_sent'), network=r.get('net'))
    out.update(plan_fetch_info())
    out['how_to_read_this'] = ('At home the stick sends each set to the home server (the service) within seconds of the stop '
                               'and does not report how many it still holds; away it reports with each check-in. A '
                               'set the user just did that is newer than newest_set_on_the service has not arrived yet: the stick may be '
                               'out of Wi-Fi or hotspot reach, or asleep.')
    return out, len(q)


def read_tabs(*names, context=False):
    """Several tabs read at the same time: one call ("readmany", lift-exercise-facts) where the sheet's script knows it,
    else one call to the script each, in parallel (the answer waits for the slowest, not for all of them in turn).
    {name: rows}; a tab not made yet is []."""
    import concurrent.futures
    try:
        got = sheet._need().read_many(list(names))
        if context:
            for table in names:
                if table in got:
                    coach_history.check_headers(sheet, table, got[table][0])
        out = {n: [dict(zip(got[n][0], r)) for r in got[n][1]] if n in got else [] for n in names}
        return {n: sheet.live(v) if n in ('Sets', 'Reps') else v for n, v in out.items()}
    except NotImplementedError:
        pass
    with concurrent.futures.ThreadPoolExecutor(len(names)) as ex:
        futs = {n: ex.submit(sheet_rows_or_none, n, context=context) for n in names}
        return {n: f.result() for n, f in futs.items()}


def _with_variations(out, row, kept=None):
    facts = HIST.variations(row, kept)
    for k, h in (('planned_variation', 'Planned variation'), ('actual_variation', 'Actual variation')):
        if k in facts:
            out[h] = facts[k]
        else:
            out.pop(h, None)  # Only the recording's own facts can supply these fields.


def with_times(row, tm, reps_of, *, kept=None):
    """A Sets row with the fields the connector adds (guide.FIELDS): Rep speeds (m/s), Eccentric times (s), Rep order,
    Start, End, and Rest before (s)."""
    rec = str(row.get('Recording', ''))
    t = tm.get(rec) or {}
    row = dict(row)
    row['Rep speeds (m/s)'] = HIST.rep_speeds(reps_of.get(rec))

    # summary on this machine, data.py's decision from the movement)
    row['Eccentric times (s)'] = HIST.eccentric_times(reps_of.get(rec))
    setup = HIST.TD.recorded_setup(row, kept)
    row.pop('Setup', None)  # Only a recording can supply these facts.
    if setup:
        row['Setup'] = setup
    row['Movement'] = _recorded_movement(row, kept)
    row['Rep order'] = phase_context(sheet.replay_info(rec), row.get('Exercise'), row, setup)['rep_order']
    _with_variations(row, row, kept)
    row['Start'] = t.get('start', '')
    row['End'] = t.get('end', '')
    row['Rest before (s)'] = '' if t.get('rest') is None else t['rest']
    return row


def _num(v):
    f = HIST.TD._f(v)
    return None if f is None else (int(f) if f.is_integer() else f)


def compact(row, ps, tm, reps_of, warm):
    """One set in the start call's compact shape (fields left out when blank or ordinary: see START_KEYS)."""
    rec = ps['rec']
    t = tm.get(rec) or {}
    c = {'rec': rec, 'start': t['start'][11:19] if t.get('start') else str(row.get('Time') or '')}
    c['movement'] = _confirmed(ps.get('movement')) if 'movement' in ps else _recorded_movement(row)
    for k in ('planned_variation', 'actual_variation', 'setup'):
        if ps.get(k):
            c[k] = ps[k]

    for k, v in (('weight', _num(row.get('Weight (lb)'))), ('reps', _num(ps.get('reps')))):
        if v is not None:
            c[k] = v
    if ps['source'] != 'plan':
        c['count'] = {'said': 'said', 'none': 'none'}[ps['source']]
    if ps['ask']:
        c['ask'] = True
    for k, h in (('best', 'Best speed (m/s)'), ('slowed', 'Slowed (%)'), ('past', 'Past limit at rep')):
        v = _num(row.get(h))
        if v is not None:
            c[k] = v
    sp = HIST.rep_speeds(reps_of.get(rec))
    if sp:
        c['speeds'] = sp
    lw = HIST.eccentric_times(reps_of.get(rec))
    if lw and set(lw.replace(' | ', ', ').split(', ')) != {'-'}:
        c['eccentric'] = lw
    if t.get('rest') is not None:
        c['rest'] = t['rest']
    note = str(row.get('Note') or '').strip()
    if note:
        c['note'] = note
    if rec in warm:
        c['warm_up'] = True
    return c


def t_setup_status(a):
    """Account-local observations only. No plan cache refresh, profile date fixes or sync jobs."""
    if a:
        raise Refused('setup_status takes no arguments. It checks only the connected account.')
    w = sheet._need()
    try:
        raw = w.read_many(['Profile', 'Program', 'Plan', 'Sets'])
    except NotImplementedError:  # older sheet script
        tabs = sheet._read_tabs(w)
        profile, sets = (sheet_rows_or_none(name) for name in ('Profile', 'Sets'))
    else:
        tabs = {name: {'headers': h, 'rows': rows} for name, (h, rows) in raw.items()}

        def records(name):
            tab = tabs.get(name, {})
            return [dict(zip(tab['headers'], row)) for row in tab.get('rows', [])]

        profile, sets = records('Profile'), records('Sets')

    current = sheet.parse_profile(profile)['current']
    sections = {key: name in current for name, key in sheet.PROFILE_KEYS.items()}
    today = sheet.today_here()
    p = sheet.sort_tabs(tabs, today)
    day = p['day']
    ph = tabs.get('Plan', {}).get('headers', [])
    future = next((d for d in sorted(p['plan_dated']) if d > day and
                   sheet._check_numbered(ph, p['plan_dated'][d])[0]), None)
    source = ('dated' if day in p['plan_dated'] else 'undated' if p['plan_undated'] else 'none')
    issues = p['left_out'] + p['other_problems']
    sticks = paired_sticks()
    active = [s for s in sticks or [] if not s.get('ended')]
    last_call = max((s.get('last_seen') or 0 for s in active), default=0)
    gone = sheet.deleted_sets()
    recorded = {str(r.get('Recording') or '').strip() for r in sets} - {''} - gone.keys()
    pending = (set(sheet.queue_names()) | set(sheet.uploads.pending())) - gone.keys()
    logged_today = {str(r.get('Recording') or '').strip() for r in sets if set_day(r) == today} & recorded
    # Only one set today makes a single replay status unambiguous. The coach verifies the intended set by name.
    replay = sheet.replay_info(next(iter(logged_today))) is not None if len(logged_today) == 1 else None

    out = {'date': day, 'time_zone': ZONE, 'profile_filled': sections,
           'program_present': bool(p['program_days'] or p['program_no_day']),
           'today_plan': source, 'today_exercises': len(p['items']), 'next_dated_plan': future,
           'plan_needs_review': any(s.startswith('Plan ') for s in issues),
           'program_needs_review': any(s.startswith('Program ') for s in issues),
           'active_pairings': len(active) if sticks is not None else None,
           'last_paired_call': when(last_call),
           'last_plan_request': when((sheet.stick_fetches().get('plan') or {}).get('at')),
           'recorded_sets': len(recorded), 'recorded_today': len(logged_today),
           'single_set_replay_ready': replay, 'pending_uploads': len(pending)}
    device = dict(active[0].get('setup', {})) if len(active) == 1 else {}
    if device:
        at = device.pop('at', None)
        loaded = device.pop('plan_id', None)
        age = int(time.time()) - at if at else None
        fresh = age is not None and 0 <= age <= 150
        expected = sheet.plan_id(p['items'], p['label'], day) if p['items'] else None
        fits = len(p['items']) <= device.get('plan_rows', sheet.LEGACY_PLAN)
        device.update(report_age_s=age, fresh=fresh, plan_loaded=(
            fits and not sheet.plan_issues(p) and loaded == expected
            if fresh and expected and loaded is not None else None))
        out['device'] = device
    out['stage'], out['next_step'] = setup_step(out, device)
    return out, 0


def setup_step(out, device):
    # Only the signed report can confirm the plan. A fetch may belong to another stick.
    if out['pending_uploads'] or (device.get('fresh') and device.get('pending_sets')):
        return 'upload', ('A set is still syncing or was waiting at last contact. Check get_sets and stick_status. '
                          'Keep the stick connected or use Today → Stick in Bluefy. Never repeat the set to sync it.')
    if out['active_pairings'] == 0:
        # The tester job gets the service origin only while signed-in pages are enabled.
        base = sheet.replay_base()
        install = ''
        if base.startswith('https://'):
            install = ('Only if the owner confirms a new or expendable M5Stack StickS3 needing its first install, '
                       f'offer {base}/install/ in desktop Chrome or Edge with a USB-C data cable. '
                       'Sign in privately with the same Google account. The owner chooses the port and confirms '
                       'erasing everything, including unsent sets. Stop if unsure or unavailable. ')
        return 'pair', ('Ask what the stick shows. ' + install +
                        'If already running Workout Buddy for this service, skip installation. Scan the Wi-Fi QR '
                        'and enter the 2.4 GHz password only on the stick’s local page. Use Settings > Pair and '
                        'sign in on the phone with the same invited account. Keep codes private.')
    if (out['active_pairings'] or 0) > 1:
        return 'choose_stick', ('Match Settings → Version to the name in Today. Use the pairing ID suffix beside '
                                'that name to select the stick in get_device_status. Check only its '
                                'fresh report and verify the exercise on screen. A new stick may still need Wi-Fi.')
    if device.get('busy'):
        return 'waiting', 'Check the outstanding request in get_device_status before sending another command.'
    if device.get('report_age_s') is not None and not device['fresh']:
        return 'reconnect', ('The last report is old. Ask what this stick shows. For a new install start with '
                             'its Wi-Fi QR. Otherwise wake it with a button and recheck setup_status. '
                             'Check for unsent sets before recording again.')
    if device and device.get('report_age_s') is None and not out['recorded_today']:
        return 'verify_stick', ('This account has a pairing but no report. Ask what the stick shows. For a new '
                                'install start with its Wi-Fi QR. Otherwise check Paired as, then hold Front in '
                                'Lift to refresh. On older firmware confirm calibration and exercise manually.')
    if device.get('calibrated') == 0:
        return 'calibrate', ('Open Lift and press Front at Calibrate. Hold each position still on a table. Wait for each beep. Finish screen down. A double beep means saved. '
                             'Check calibrated again when finished. Starting calibration does not confirm it was saved.')
    if out['plan_needs_review']:
        return 'review', 'Read get_plan and review the rejected rows together before replacing anything.'
    if device.get('fresh') and out['today_exercises'] > device.get('plan_rows', sheet.LEGACY_PLAN):
        return 'review', ('This stick reports no support for more than 16 rows. Use 64-row firmware or agree '
                          'on a shorter plan before recording. The stick keeps its previous plan.')
    if out['single_set_replay_ready']:
        return 'check_log', ('One set and its replay are saved today. Verify the exercise and time with get_sets, '
                             'then use get_reps for that recording. Ask about actual reps if unconfirmed and offer its replay.')
    if out['recorded_today'] or (not device and out['recorded_sets'] and not out['today_exercises']):
        return 'check_log', ('Use get_sets to find the intended recording and get_reps for its replay. '
                             'Verify the intended recording. Ask about actual reps if unconfirmed. Do not repeat setup.')
    if out['today_exercises']:
        if out['recorded_sets'] and device.get('plan_loaded') is None:
            return 'check_log', ('Check get_sets for a delayed upload. If starting a new workout, open Lift, hold '
                                 'Front to refresh and verify the exercise on screen.')
        if device.get('plan_loaded') is True:
            return 'record', ('The stick reported today’s plan. Verify the exercise shown in Lift. Front starts the '
                              'countdown and Front again stops recording. After the set check get_sets and get_reps.')
        if device.get('sync_access') and device.get('plan_loaded') is False:
            return 'sync', ('Ask before using sync_device for this stick. Recheck setup_status for plan_loaded '
                            'afterward. A completed request alone cannot confirm the plan.')
        return 'sync', ('In Lift tap Front on No plan or Plan done, or hold Front on a set. Check setup_status again. If the stick cannot report '
                        'its plan, confirm calibration and the exercise on screen together before recording.')
    if out['next_dated_plan']:
        return 'scheduled', 'A later plan exists. Check get_plan and confirm the training date before writing another plan.'
    if out['program_needs_review']:
        return 'review', 'Read get_program and review the rejected rows together before using the schedule.'
    return 'plan', ('Ask about missing goals, experience, equipment and training days, one question at a time. '
                    'Offer to save approved details with set_profile, or skip. Review any existing program with '
                    'get_program. Agree on a date and exercises, then use set_plan and check get_plan.')


def stick_facts():
    """The two or three facts of stick_status a coach needs at the start."""
    st, _ = t_stick_status({})
    out = {'last_heard': st.get('stick_last_spoke'), 'sets_not_in_sheet_yet': len(st.get('sets_on_the service_not_in_sheet_yet') or [])}
    if st.get('battery'):
        out['battery_pct'] = st['battery'].get('percent')
    if st.get('why_waiting'):
        out['why_waiting'] = st['why_waiting']
    return out


def _speeds_sentence(first_day):
    """One short sentence when sets before the "speeds count from" date are among the days given, else ''."""
    import today
    sf = today.speeds_from()
    if not sf or not first_day or first_day.isoformat() >= sf:
        return ''
    return W('Speeds count from %s (a setting on the user\'s home server): the speed figures of earlier sets are left '
             'out of trends; their weights, reps and e1RM count.' % sf)


def _measurement_row(raw, entry, reps, context=None):
    """Join measurements to the saved facts already used in this response."""
    row = with_count(raw)
    row['Setup'] = entry.get('setup') or {}
    row['Movement'] = _confirmed(entry.get('movement'))
    if context is None:
        context = phase_context(sheet.replay_info(row['Recording']), row.get('Exercise'), row, row['Setup'])
    row['Rep order'] = context['rep_order']
    row['Eccentric times (s)'] = HIST.eccentric_times(reps)
    return row


def _recent_quality(item, row, reps_of, pending):
    """Apply the detail view's quality limits to a compact copy, retaining count and source."""
    rec = item['rec']
    mine = reps_of.get(rec, [])
    card = evidence.describe(_measurement_row(row, item, mine), mine, pending)
    if card['speed_use'] == 'withheld':
        item['speed_withheld'] = card['reason']
        for field in ('speeds', 'slowed', 'past', 'best'):
            item.pop(field, None)
    if 'caution' in card:
        item['speed_caution'] = card['caution']
    if 'reported_runs' in card:
        item['reported_runs'] = card['reported_runs']
    if (pending or 'reported_runs' in card or card.get('block_issue') or
            card.get('reps') == 0 or evidence.exercise_conflict(row, mine)):
        item.pop('eccentric', None)
    if pending:
        item['review_pending'] = True


def t_start_chat(a):


    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(5) as ex:
        f_plan = ex.submit(_fresh_plan)
        f_tabs = ex.submit(read_tabs, 'Profile', 'Sets', 'Reps')    # one call where the sheet's script knows readmany
        f_notes = ex.submit(NOTES.read_rows, sheet._need())
        tabs = f_tabs.result()
        p = f_plan.result()
        notes_rows = f_notes.result()
    sets_rows, duplicates = evidence.unique_sets(tabs['Sets'])
    corrections = sheet.actual_reps_waiting(sets_rows)
    if corrections:
        sheet.spawn('learn-sync')
    out = profile_answer(sheet.profile_view(tabs['Profile']))
    nst = NOTES.load(sheet._need(), sets_rows, rows=notes_rows)
    out.update(notes_view(nst))
    if 'left_out' in out:
        out['notes_left_out'] = out.pop('left_out')
    tv = today_view(p)
    out['today'] = {k: v for k, v in tv.items() if k in ('today', 'comes_from', 'the_stick_shows',
                                                        'planned_variations', 'delivery_warning', 'note') or
                    (k == 'left_out' and v)}
    out['times'] = 'local time (%s, UTC%s)' % (ZONE, HIST.utc_offset())
    days = HIST.Days(sets_rows, sheet.today_here())
    out['today'].update(day_ahead(p, days.today in days.by_day))
    reps_of = HIST.reps_by_recording(tabs['Reps'])
    changed = _history_corrections(days)
    names = days.names()
    # the exercises: today's plan, in its order; with none, those of the last 3 days trained
    order = []
    for it in p.get('items', []):
        k = sheet.ex_key(it['exercise'])
        if k and k not in [o[0] for o in order]:
            order.append((k, it['exercise']))
    if order:
        out['exercises_from'] = 'today\'s plan'
    else:
        for d in reversed(days.days[-3:]):
            for s in days.by_day[d]:
                if s['key'] and s['key'] not in [o[0] for o in order]:
                    order.append((s['key'], names[s['key']]))
        out['exercises_from'] = ('no plan today: the exercises of the last %d days trained instead, the latest day '
                                 'first' % len(days.days[-3:]) if order else 'no plan today and no sets recorded yet')
    want = set()
    for k, _ in order:
        want |= set(days.days_of(k)[-3:])
    # Include the latest day even when a new exercise is absent from the plan.
    if days.days:
        want.add(days.days[-1])
    visible = {s['rec']: s for d in sorted(want) for s in days.by_day[d]}
    need = [days.rows[rec] for rec in visible]
    tm = HIST.timing(need, reps_of)
    _, gaps, sync, waiting, changed = _sync(need, tm, corrections, changed)
    evidence.warn_duplicates(sync, gaps, duplicates)
    if duplicates:
        out['recording_conflicts'] = len(duplicates)
    out['sync'] = sync
    rec = sync.get('latest_visible')
    if rec:
        row = _measurement_row(days.rows[rec], visible[rec], reps_of.get(rec, []))
        evidence.corrected(row, changed)
        out['latest_evidence'] = dict(recording=rec, exercise=row.get('Exercise'), start=tm[rec]['start'],
                                      **evidence.describe(row, reps_of.get(rec, []), rec in waiting))
    import today
    exs = []
    first_shown = None
    for k, name in order:
        e = {'exercise': names.get(k, name)}
        if today.sides_of(e['exercise']):
            e['one_side_at_a_time'] = True
        e.update(stated(e['exercise'], days.on(k, e['exercise']) if days.days_of(k) else None))
        mine = [j for j in nst.live if j['key'] and j['key'] == k]
        if mine:
            e['notes'] = [{'id': j['id'] or None, 'text': j['text'], 'until': NOTES.until_words(j, nst.today)}
                          for j in mine]
        rec_days = days.days_of(k)[-3:]
        if not rec_days:
            e['recent'] = []
            e['note'] = 'Never recorded: no set of this exercise is in the sheet (matched by name, ignoring case and spacing).'
        else:
            e['recent'] = []
            for d in rec_days:
                warm = days.day(d)['warm']
                entries = [s for s in days.by_day[d] if s['key'] == k]
                entries.sort(key=lambda s: evidence.order(days.rows[s['rec']], tm))
                recent = [compact(days.rows[s['rec']], s, tm, reps_of, warm) for s in entries]
                if PAIRED is not None:
                    for item in recent:
                        evidence.add_gap(item, gaps, item['rec'], compact=True)
                        _recent_quality(item, days.rows[item['rec']], reps_of, item['rec'] in waiting)
                        if item['rec'] in changed:
                            n = changed[item['rec']]
                            item['count'] = 'none' if n is None else 'said'
                            if n is None:
                                item.pop('reps', None)
                                item['ask'] = True
                            else:
                                item['reps'] = n
                                item.pop('ask', None)
                e['recent'].append({'date': d.isoformat(), 'sets': recent})
            first_shown = min(first_shown or rec_days[0], rec_days[0])
            e['history'] = HIST.small_history(days, k)
        exs.append(e)
    out['exercises'] = exs
    out['movement_defaults'] = _movement_defaults()
    out.update(_chat_movement(p, days, names, out['movement_defaults']))
    sn = _speeds_sentence(first_shown)
    if sn:
        out['speeds_note'] = sn
    out['consistency'] = HIST.last_weeks(days)
    try:
        out['stick'] = stick_facts()
    except Exception as e:  # noqa: BLE001 (never in the way of the rest)
        out['stick'] = {'note': 'not known now (%s): call stick_status' % type(e).__name__}
    return out, sum(len(r['sets']) for e in exs for r in e['recent'])


def _history(days, keys, by, first, last):
    import today
    sf = today.speeds_from()
    names = days.names()
    blocks = []
    for k in keys:
        ds = [d for d in days.days_of(k) if first <= d <= last]
        if not ds:
            continue
        per = {d: HIST.period(d, by) for d in ds}
        speed_details = {}
        fig = HIST.figures(days, k, per, sf, speed_details)
        b = {'exercise': names[k], 'first': ds[0].isoformat(), 'days': len(ds),
             'cols': ['period', 'days', 'sets', 'top', 'e1rm', 'slowed'],
             'rows': [[q, fig[q]['days'], fig[q]['sets'], fig[q]['top'], fig[q]['e1rm'], fig[q]['slowed']]
                      for q in sorted(fig)]}
        b.update(stated(names[k], days.on(k, names[k])))
        b.update(speed_details)
        if today.sides_of(names[k]):
            b['one_side_at_a_time'] = True
        blocks.append(b)
    return blocks


def _history_quality(days, tabs, keys, changed):
    """Use the same saved setup and movement that Days already read for each historical set."""
    wanted = set(keys)
    entries = {s['rec']: s for day in days.by_day.values() for s in day
               if s['key'] in wanted and s['slowed'] is not None}
    if not entries:
        return
    rows = [days.rows[rec] for rec in entries]
    pending = set(sheet.queue_names()) | set(sheet.uploads.pending())
    pending.update(rec for rec, _, _ in sheet.actual_reps_waiting(rows))
    pending.update(changed)
    reps_of = HIST.reps_by_recording(r for r in tabs['Reps'] if r.get('Recording') in entries)
    for rec, entry in entries.items():
        mine = reps_of.get(rec, [])
        row = _measurement_row(days.rows[rec], entry, mine)
        quality = evidence.describe(row, mine, rec in pending)
        if quality['speed_use'] == 'withheld':
            entry['slowed'] = None
            entry['speed_withheld'] = quality['reason']
        else:
            # Attribute the measurement to the same sheet revision as the detail view.
            entry['speed_source'] = sheet.count_source(row.get('Counted by'))


def t_get_history(a):
    ex = a.get('exercise')
    by = a.get('by')
    if ex is not None and (not isinstance(ex, str) or not ex.strip()):
        raise Refused('exercise must be an exercise\'s name as in get_sets, or left out for every exercise.')
    if by is not None and by not in HISTORY_BY:
        raise Refused('by must be "session", "week" or "month", or left out (the finest that keeps the answer short).')
    tabs = read_tabs('Sets', 'Reps') if PAIRED is not None else None
    rows, duplicates = evidence.unique_sets(tabs['Sets'] if tabs is not None else sheet_rows_or_none('Sets'))
    days = HIST.Days(rows, sheet.today_here())
    warning = {}
    if duplicates:
        warning = dict(recording_conflicts=len(duplicates), note='Sets with repeated recording IDs are omitted.')
    names = days.names()
    if ex is not None:
        k = sheet.ex_key(ex)
        if k not in names:
            if warning:
                return dict(warning, exercise=ex, exercises_recorded=sorted(names.values())), 0
            return {'exercise': ex, 'note': 'No set of "%s" is in the sheet (names are matched ignoring case and '
                    'spacing).' % ex[:40], 'exercises_recorded': sorted(names.values())}, 0
        keys = [k]
    else:
        keys = sorted(names, key=lambda x: days.days_of(x)[0])
    if not days.days:
        return warning or {'note': 'The sheet has no sets yet.'}, 0
    if tabs is not None:
        changed = _history_corrections(days)
        _history_quality(days, tabs, keys, changed)
    first, last = days.days[0], days.today
    if ex is not None:
        first = days.days_of(keys[0])[0]
    tried = [by] if by else list(HISTORY_BY)
    for b in tried:
        blocks = _history(days, keys, b, first, last)
        if HIST.tokens(blocks) <= HISTORY_BUDGET or b == tried[-1]:
            break
    out = {'by': {'session': 'session (one row per day trained)', 'week': 'week (from Monday)', 'month': 'month'}[b],
           'from': first.isoformat(), 'to': last.isoformat(), 'exercises': blocks,
           'units': dict(top='lb x reps', e1rm='lb', slowed='%'),
           'slowed_count_order': list(HIST.SLOWED_COUNT_ORDER)}
    if not by and b != 'session':
        out['why_this_grouping'] = ('the finest grouping that keeps the answer short (about %d tokens); ask with by '
                                    'and one exercise for more detail' % HISTORY_BUDGET)
    if not by and HIST.tokens(blocks) > HISTORY_BUDGET:
        out['why_this_grouping'] = 'by month is the coarsest there is; ask for one exercise for a shorter answer'
    out['consistency'] = HIST.consistency(days, first, last, 'month' if b == 'month' else 'week')
    sn = _speeds_sentence(first)
    if sn:
        out['speeds_note'] = sn
    unnamed = sum(1 for d in days.days if first <= d <= last for s in days.by_day[d] if not s['key'])
    if unnamed and ex is None:
        out['no_exercise_name'] = '%d sets have no exercise name: they count in consistency only.' % unnamed
    out.update(warning)
    return out, sum(len(b_['rows']) for b_ in blocks)


CTX = threading.local()          # the request being answered: its session id (Mcp-Session-Id), when the client sent one
CLIENTS = {}                     # session id -> (the client's own name from initialize, when it was seen)
CLIENTS_MAX = 500
CLIENTS_LOCK = threading.Lock()


def remember_client(info):
    """A new session for an initialize: its id, with the client's name kept for "Written by" (in memory only: after a
    restart of this service an older session's notes say "a coach")."""
    sid = secrets.token_hex(16)
    name = NOTES.clean_by(info.get('title') or info.get('name') if isinstance(info, dict) else '')
    with CLIENTS_LOCK:
        if len(CLIENTS) >= CLIENTS_MAX:
            for k in sorted(CLIENTS, key=lambda k: CLIENTS[k][1])[:CLIENTS_MAX // 5]:
                del CLIENTS[k]
        CLIENTS[sid] = (name, time.time())
    return sid


def client_name():
    sid = getattr(CTX, 'sid', None)
    with CLIENTS_LOCK:
        c = CLIENTS.get(sid) if sid else None
    return c[0] if c else NOTES.A_COACH


def _notes_state(sets_rows=None):
    """The notes judged (what was noticed written), with the Sets rows read alongside when not given."""
    w = sheet._need()
    if sets_rows is None:
        tabs = {}
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(2) as ex:
            f_s = ex.submit(sheet_rows_or_none, 'Sets')
            f_n = ex.submit(NOTES.read_rows, w)
            sets_rows, got = f_s.result(), f_n.result()
        return NOTES.load(w, sets_rows, rows=got), sets_rows
    return NOTES.load(w, sets_rows), sets_rows


def notes_view(st, ended_days=NOTES.ENDED_DAYS, by=False):
    today = st.today
    out = {'notes': [NOTES.item(j, today, by=by) for j in st.live],
           'ended_lately': [NOTES.item(j, today, by=by, ended=True) for j in st.ended_within(ended_days)]}
    lo = st.left_out()
    if lo:
        out['left_out'] = lo
    return out


def t_get_notes(a):
    days = a.get('ended_days', NOTES.ENDED_DAYS)
    if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= NOTES.ENDED_DAYS_MAX:
        raise Refused('ended_days must be a whole number from 0 to %d.' % NOTES.ENDED_DAYS_MAX)
    st, _ = _notes_state()
    out = notes_view(st, days, by=True)
    if not st.made:
        out['note'] = 'No note has been written yet (the Notes tab is made with the first one).'
    out['ended_days'] = days
    return out, len(out['notes']) + len(out['ended_lately'])


def t_add_note(a):
    ex = a.get('exercise')
    if ex is not None and not (isinstance(ex, str) and not ex.strip()):
        ex = check_name(ex)
    else:
        ex = ''
    w = sheet._need()
    sets_rows = sheet_rows_or_none('Sets')
    try:
        j, st = NOTES.add(w, a.get('text'), a.get('until'), ex, client_name(), sets_rows)
    except NOTES.NoteError as e:
        raise Refused(str(e))
    out = {'stored': {'id': j['id'], 'text': j['text'], 'until': j['until'], 'exercise': j['exercise'] or None,
                      'written': NOTES.stamp(j['written']), 'written_by': j['by']},
           'ends': NOTES.until_words(j, st.today), 'live_notes': len(st.live)}
    if not out['stored']['exercise']:
        del out['stored']['exercise']
    if ex and sheet.ex_key(ex) not in {sheet.ex_key(r.get('Exercise', '')) for r in sets_rows}:
        out['note'] = ('No set of "%s" is in the sheet yet (names are matched ignoring case and spacing): check the name '
                       'is the one the stick will record.' % ex)
    return out, 1


def t_end_note(a):
    nid = a.get('id')
    if isinstance(nid, bool) or not isinstance(nid, (int, str)) or not str(nid).strip():
        raise Refused('id must be the note\'s id, as get_notes gives it.')
    reason = a.get('reason')
    if reason is not None and not isinstance(reason, str):
        raise Refused('reason must be text.')
    reason = re.sub(r'\s+', ' ', reason or '').strip()
    if len(reason) > NOTES.REASON_MAX:
        raise Refused('A reason is at most %d letters.' % NOTES.REASON_MAX)
    w = sheet._need()
    try:
        j, already = NOTES.end(w, nid, 'ended by the coach' + (': ' + reason if reason else ''),
                               sheet_rows_or_none('Sets'))
    except NOTES.NoteError as e:
        raise Refused(str(e))
    if already:
        return {'id': j['id'], 'already_ended': j['ended'], 'note': 'This note had already ended; nothing was written.'}, 0
    return {'id': j['id'], 'ended': j['ended'], 'text': j['text']}, 1


IMPL = {'start_chat': t_start_chat, 'get_history': t_get_history, 'get_sets': t_get_sets, 'get_reps': t_get_reps, 'get_plan': t_get_plan, 'set_plan': t_set_plan,
        'get_program': t_get_program, 'set_program': t_set_program, 'get_program_samples': t_get_program_samples,
        'get_profile': t_get_profile, 'set_profile': t_set_profile, 'correct_set': t_correct_set,
        'delete_set': t_delete_set, 'restore_set': t_restore_set,
        'get_exercises': t_get_exercises, 'set_exercise': t_set_exercise,
        'setup_status': t_setup_status, 'stick_status': t_stick_status, 'add_note': t_add_note, 'end_note': t_end_note, 'get_notes': t_get_notes}


def call_tool(name, args):
    """(text, is_error). Never raises. One log line: tool, outcome, rows, ms (never the arguments' words)."""
    t0 = time.time()
    rows, outcome = 0, 'ok'
    try:
        if CALLS.add('all') > CALLS_PER_MIN:
            outcome = 'too-many'
            return 'Too many calls this minute (at most %d). Wait a minute and try again.' % CALLS_PER_MIN, True
        if count(tool=name)['calls'] > CALLS_PER_DAY:
            outcome = 'too-many-day'
            return 'Too many calls today (at most %d). Try again tomorrow.' % CALLS_PER_DAY, True
        if not BUSY.acquire(timeout=30):
            outcome = 'busy'
            return 'The connector is busy; try again in a few seconds.', True
        try:
            out, rows = IMPL[name](args if isinstance(args, dict) else {})
        finally:
            BUSY.release()
        return json.dumps(out, ensure_ascii=False, default=str), False
    except Refused as e:
        outcome = 'refused'
        return str(e), True
    except sheet.SheetError as e:
        outcome = 'sheet-error'
        msg = str(e)
        if 'no sheet address' in msg:
            return ('The workout sheet is not connected on the user\'s home server yet, so nothing can be read or '
                    'written. Tell the user.'), True
        return 'The sheet did not answer this time (%s). Try again in a minute.' % msg[:120], True
    except Exception as e:   # a fault here: said plainly, logged by kind only
        outcome = 'fault:' + type(e).__name__
        return ('Something went wrong on the user\'s home server (%s). Try again; if it repeats, tell the user.'
                % type(e).__name__), True
    finally:
        log('call %s %s rows=%d ms=%d' % (name, outcome, rows, (time.time() - t0) * 1000))


# ------------------------------------------------------------------ the protocol (JSON-RPC over plain POST)
class Slots:
    """AT_ONCE tool calls at the same time across processes that share COACH_DIR (one file lock a slot), for
    `coach.py call`: the same limit BUSY gives the service, which answers every call in one process."""
    def __init__(self, d, n):
        self.paths = [os.path.join(d, 'busy.%d' % i) for i in range(n)]
        self.fd = None

    def acquire(self, timeout):
        _private_dir()
        end = time.time() + timeout
        while True:
            for p in self.paths:
                fd = os.open(p, os.O_RDWR | os.O_CREAT, 0o600)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.fd = fd
                    return True
                except OSError:
                    os.close(fd)
            if time.time() >= end:
                return False
            time.sleep(0.1)

    def release(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def shared_minute():
    """The calls of this minute so far, kept in COACH_DIR/minute.json under a lock, so that CALLS (which call_tool
    counts in memory) sees the calls other processes made this minute; this call is counted in the file here and in
    memory by call_tool."""
    _private_dir()
    fd = os.open(os.path.join(DIR, 'minute.lock'), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        p = os.path.join(DIR, 'minute.json')
        try:
            with open(p) as f:
                c = json.load(f)
        except (OSError, ValueError):
            c = {}
        m = int(time.time() // 60)
        n = c.get('n', 0) if c.get('minute') == m and isinstance(c.get('n'), int) else 0
        tmp = p + '.tmp'
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as f:
            json.dump({'minute': m, 'n': n + 1}, f)
        os.replace(tmp, p)
    finally:
        os.close(fd)
    with CALLS.lock:
        CALLS.minute, CALLS.n = m, {'all': n}


def cmd_call(name, by, raw):
    """`coach.py call NAME [--by APP]`: one tool call in this process, its arguments as JSON on stdin (raw); prints one
    line {"text", "isError"} as the service would answer it. The testers' connector (testers/connector.py) runs this in
    a tester's environment, one process a call: call_tool's own limits (a minute, a day, at once), log and words."""
    global BUSY
    if name not in TOOL_NAMES:
        print(json.dumps({'text': 'Unknown tool: %s' % str(name)[:40], 'isError': True}))
        return 2
    try:
        args = json.loads(raw) if raw.strip() else {}
    except ValueError:
        print(json.dumps({'text': 'The arguments are not JSON.', 'isError': True}))
        return 2
    BUSY = Slots(DIR, AT_ONCE)
    shared_minute()
    if by:
        CTX.sid = remember_client({'name': by})
    text, err = call_tool(name, args)
    print(json.dumps({'text': text, 'isError': err}, ensure_ascii=False))
    return 0


def main(argv):
    cmd = argv[0] if argv else 'help'
    rest = argv[1:]
    if cmd == 'call' and rest:

        by = rest[rest.index('--by') + 1] if '--by' in rest and rest.index('--by') + 1 < len(rest) else ''
        return cmd_call(rest[0], by, sys.stdin.read())
    elif cmd == 'tools':

        print(json.dumps({'tools': TOOLS, 'instructions': INSTRUCTIONS, 'version': VERSION}, ensure_ascii=False))
    else:
        print(__doc__)
        return 0 if cmd in ('help', '-h', '--help') else 1
    return 0


import coach_history
coach_history.install(sys.modules[__name__], 'projected')

if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
