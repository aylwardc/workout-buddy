import html
import json
import re

# key -> title, sub (the line under it), read / look / do (the info panel: How to read it / What to look for / Details).
# '{unit}' is filled with the weight unit.
WORDS = {

    # rows for that weekday folded under it, read-only and headed so nobody takes them for the plan
    'noplan': dict(
        title='No planned sets',
        sub='A coach writes the plan from your program.',
        sets='Every set is shown as it was done.',
        none='To record a set, ask your coach to plan an exercise for this day.',
        prog='From your program for {weekday}s; not on the stick',
        prog_sub=('What your program holds for this weekday, for you and your coach to read. It is not the plan: the '
                  'stick shows only a plan, and your coach writes it from these rows.'),
        rule='Rule'),
    'next': dict(
        title='Up next',
        sub='The next set of today’s plan, and the plates for one side of the bar.',
        read=('The set to do next, in the order of today’s plan: the first set not done yet after the last one you '
              'did. The plates drawn are the ones to put on EACH side of the bar, largest first, each with its weight. '
              'As soon as a recorded set reaches the service (a few seconds after you stop the stick, when it is on '
              'Wi-Fi) its row fills in and this moves on to the next. Tap the set to go to its exercise.'),
        look='That the exercise, weight and reps match what the stick shows you before you start.',
        do='A recorded set outside the plan gets its own row marked extra.'),
    'bar': dict(
        title='The bar and the stick',
        read=('The bar seen from where you stand, your left on the left, loaded for the set marked in the list below '
              '(the next set at first; tap any row to see its plates here). The plates on each side are drawn largest '
              'nearest the middle, each with its weight; the line under the drawing adds them up, from the bar and '
              'plates set under "Bar and plates" at the end of the page. The stick is drawn five times larger than '
              'life, so its screen, its button and its USB end can be seen. Drag it, or the button above it, to where it sits on your bar; it '
              'snaps to the middle and to just inside each collar. A tap on the button turns it end for end, so the drawing’s USB '
              'end points the way the real one does. For an exercise where you wear the stick (a pull-up), switch to '
              '"On me". For a machine, choose "Weight stack" '
              'for the plates that rise, "Handle" for a grip, rope or strap, or "Other part" for a lever, sled or seat. The weight is the '
              'setting you log. The picture only illustrates movement.'),
        look=('A weight the plates cannot make exactly is drawn as the nearest loading below it, and the line says how '
              'much is missing. For the stick: put it where you usually clip it for this exercise; within a hand’s '
              'width is enough.'),
        do=('Where the stick sits is kept for this exercise and saved as you change it; sets already recorded keep the '
            'place they were recorded with. Which way round it sits matters most: it will let replays name your left '
            'and right end of the bar, and which way is forward (replays do not use it yet). If your gym has other '
            'plates or a different bar, change them under "Bar and plates": every set is worked out again, and your '
            'coach sees the plates you set. "Switch sides during the set" is for an exercise done one leg or one arm, then the '
            'other, in one recording (a split squat, a one-arm row): switched on, every count of it is a count a side '
            '(the plan\'s 7 means 7 with each side), and each side\'s speeds are worked out apart. Only you can say it; '
            'the stick does not guess it. It applies to sets that arrive from then on; sets already recorded keep their rows until they are counted again. '
            'Think about the weight when choosing which half comes first. Lowering the weight is eccentric. '
            'Pushing or pulling to lift the weight is concentric, whichever way the stick travels. Until you or your '
            'coach say which, each set is read for it from its own movement. On a moving part of a machine, say whether the lift (concentric) moves '
            'the stick up or down. Use the same machine name on each visit. Compare speeds only for the same machine, '
            'placement, direction and movement variation. Use “Correct this setup” under a completed set to change only that set. These '
            'settings stay folded under one line on the card; tap the line to change them. A new exercise shows them '
            'open once, until you tap Done.')),
    'figures': dict(
        title='Today’s stats',
        sub='Every set recorded today.', sub_plan='What today’s plan adds up to. Nothing recorded yet.',
        sub_past='Every set recorded that day.', sub_ahead='What the plan for that day adds up to.',
        read=('Sets and reps count every recorded set (a set done one side at a time counts both sides; partial reps '
              'are left out). Time runs from the first set to the last. Tonnage is every counted rep times the weight '
              'on the bar, in {unit}; an exercise done on the body is counted apart, because only the weight you added '
              'is known. "Past the mark" counts sets in which a rep got slower than that set’s slowdown mark. '
              'Before any set is recorded, the plan’s own totals are shown, marked "planned".'),
        look='The totals include completed sets across all exercises.',
        do=('Open Replay on a completed set to see each rep’s lifting and lowering times. '
            'A slowdown mark compares rep speeds within that set.')),
    'exercise': dict(
        title='',
        read=('One row per planned set: warm-ups as the plan lists them, then the working sets; a set the plan did not '
              'have gets its own row, marked extra. Beside each set, the plates for ONE side of the bar, largest first: '
              'each size has its own colour and its weight under it ("2×45" is two 45s; "+1" means the plates set here '
              'fall 1 {unit} short). A done row adds a small bar per rep (taller is faster), the best and the last '
              'rep’s speed (m/s, in the lift (concentric)), how much the set slowed and its slowdown mark, and a link to its '
              'replay. Tap a row to draw its plates on the bar above.'),
        look=('A set that slowed much more than the others of the same exercise, or passed its mark early. "How many '
              'reps?" on a row: that set has no count yet, or the movement does not show the plan\'s count clearly.'),
        do=('Tap "How many reps?" when it shows and answer: a count you give is the set\'s count, and it also teaches '
            'the counting that is being built. Open the '
            'replay of any set that looks different from the rest. Describe the movement under Future sets to help '
            'your coach understand that variation. Use Movement on a completed set to change only that recording. '
            'You can record without answering. These descriptions leave counts and speeds unchanged.')),
    'epley': dict(
        title='Estimated max, from reps and weight',
        sub='A floor from your heaviest working set, by the Epley formula.',
        read=('Weight × (1 + reps ÷ 30), on the working set of the day that gives the most. For a set done '
              'one side at a time it uses one side’s reps (7 a side is 7, not 14).'),
        look='The weight and reps used in the estimate appear beside it.',
        do='The formula cannot tell how many more reps were possible or measure your actual maximum.'),
}


# what is set, in plain words; a fact nobody has stated is said as such (no colour, no alarm)
FACT_LINE = dict(
    on={'bar': 'Stick on the bar', 'body': 'Stick worn on you', 'weight stack': 'Stick on the weight stack',
        'handle': 'Stick on the handle or attachment', 'moving part': 'Stick on a moving part'},
    on_unsaid='Stick place not said',
    conc={'up': 'the lift moves it up', 'down': 'the lift moves it down'},
    conc_unsaid='which way it moves not said',
    starts={'eccentric': 'starts with the lowering', 'concentric': 'starts with the lift'},
    starts_unsaid='first half not said',
    sides={True: 'one side at a time', False: 'both sides together'},
    ask_title='Set up this exercise',
    ask_sub='Your choices save as you tap.',
    change='Change setup', done='Done')


def setup_words(setup):
    """A recording's own description. An exercise default cannot describe an earlier set."""
    if setup.get('uncertain'):
        return 'Setup unknown at recording time'
    on = setup.get('stick_on')
    parts = [FACT_LINE['on'].get(on), setup.get('machine')]
    if on in ('moving part', 'handle'):
        parts.append(FACT_LINE['conc'].get(setup.get('concentric_is')))
    parts.append(FACT_LINE['starts'].get(setup.get('starts_with')))
    return ' · '.join(s for s in parts if s)


def facts_line(e):
    """The folded line of an exercise card (an entry of today.day_model's exercises): 'Stick on the bar · starts with the
    lowering · both sides together'."""
    w = FACT_LINE
    pl = e.get('placement') or {}
    on = pl.get('on') if pl.get('on') in w['on'] else None
    parts = [w['on'][on] if on else w['on_unsaid']]
    if pl.get('machine'):
        parts.append(pl['machine'])
    if on in ('moving part', 'handle'):
        parts.append(w['conc'][e.get('concentric') or 'up'] if e.get('concentric_stated') else w['conc_unsaid'])
    parts.append(w['starts'].get(e.get('starts')) or w['starts_unsaid'])
    parts.append(w['sides'][bool(e.get('sides'))])
    return ' · '.join(parts)


ABOUT = [
    ('Today first matches the plan version, row and set number on the recording. Exercise and weight can help '
     'place other sets on the page. Only a matching plan can supply a planned variation. Tell your coach which '
     'variation you did to confirm or change it for one set.'),
    ('Answers you give here go the same way as an answer on the stick or to your coach: into the sheet’s "Actual '
     'reps", and the count you give is the set\'s count; it also teaches the counting that is being built. The later '
     'answer wins, whichever way it came.'),
    ('Delete, under a set’s numbers, takes a set that was not a real one (a press in a pocket, a test) out of your '
     'log: off this page, out of the sheet, and your coach no longer sees it. Its recording is kept: the day’s deleted '
     'sets are listed at the foot of its sets, each with Put back.'),
    ('Speeds and counts come from one motion sensor on the bar; nothing here was checked against a tape measure or a '
     'video.'),
    ('The service keeps each day: the plan as the stick was given it, the sets, these figures and your bar, plate and stick '
     'settings, for a history later.'),
]

CSS = r"""
:root{color-scheme:light;--page:#f3f3f1;--bg:#fff;--ink:#191919;--ink2:#5f5f5f;--grid:#e7e7e7;--axis:#bdbdbd;--line:#e2e2df;
 --bad:#b3261e;--acc:#2370cd;--acc-ink:#fff;--soft:#eef4fc;--c1:#257de0;--steel:#a9a9a9;--steel2:#cfcfcf;
 --dev:#2a2a2a;--scr:#cfe3f7;--btn:#2f8be6}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--page:#101010;--bg:#1b1b1b;--ink:#efefef;--ink2:#a3a3a3;--grid:#303030;
 --axis:#555;--line:#2c2c2c;--bad:#ff8a80;--acc:#338ced;--acc-ink:#0b0b0b;--soft:#16243a;--c1:#338ced;
 --steel:#6a6a6a;--steel2:#4a4a4a;--dev:#d9d9d9;--scr:#1d3c5c;--btn:#4aa3ff}}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%;overflow-anchor:none}
body{margin:0;background:var(--page);color:var(--ink);font:15px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;overflow-wrap:anywhere}
main{max-width:760px;margin:0 auto;padding:8px max(12px,env(safe-area-inset-right)) calc(env(safe-area-inset-bottom) + 28px) max(12px,env(safe-area-inset-left))}
a{color:var(--acc)}
.top{display:flex;justify-content:space-between;align-items:center;gap:8px}
.top a{display:inline-flex;align-items:center;min-height:40px;font-size:14px;text-decoration:none}
h1{font-size:22px;line-height:1.2;margin:2px 0 2px;font-weight:650}h2{font-size:17px;margin:0;font-weight:650;line-height:1.25}
h3{font-size:15px;margin:0;font-weight:650;line-height:1.25}.info h4{font-size:13px;margin:10px 0 2px;font-weight:650}
h2 .cnt{font-size:13px;font-weight:500;color:var(--ink2);margin-left:8px;white-space:nowrap;font-variant-numeric:tabular-nums}
.when{color:var(--ink2);font-size:13px;margin:0 0 6px}
.days{display:flex;gap:8px;margin:4px 0 8px}.days a,.days span{flex:1;display:flex;align-items:center;justify-content:center;min-height:40px;
 border:1px solid var(--line);border-radius:10px;background:var(--bg);font-size:13.5px;text-decoration:none;color:var(--ink)}
.days span{color:var(--ink2);opacity:.5}
.fresh{font-size:12.5px;color:var(--ink2);margin:0 0 4px}
.notes{list-style:none;margin:8px 0 0;padding:0}.notes li{border-top:1px solid var(--line);padding:8px 0}.notes li:first-child{border-top:0}.notes p{margin:0 0 4px}.notes small{color:var(--ink2);font-size:12.5px;line-height:1.3;display:block}.notes .ctl{margin-top:6px}.card .notes.in{margin:6px 0 4px;background:var(--bg2,transparent)}
.card{background:var(--bg);border:1px solid var(--line);border-radius:14px;padding:12px;margin:12px 0;min-width:0}
.ch{display:flex;gap:8px;align-items:flex-start;justify-content:space-between}
.cs{color:var(--ink2);font-size:13px;margin:2px 0 8px}
.ib{flex:none;width:40px;height:40px;margin:-8px -6px 0 0;border-radius:50%;border:0;background:transparent;color:var(--acc);font:600 15px/1 Georgia,serif;
 display:flex;align-items:center;justify-content:center;cursor:pointer}
.ib span{display:flex;align-items:center;justify-content:center;width:24px;height:24px;border-radius:50%;border:1.5px solid currentColor;font-style:italic}
.ib[aria-expanded=true] span{background:var(--acc);color:var(--acc-ink);border-color:var(--acc)}
.info{background:var(--soft);border-radius:10px;padding:2px 12px 10px;margin:0 0 10px;font-size:14px}
.info p{margin:0}.ic{margin-top:10px;min-height:36px;font:inherit;font-size:13px;padding:4px 12px;border-radius:9px;border:1px solid var(--line);background:var(--bg);color:var(--ink)}
.nx .go{display:block;position:relative;width:100%;padding:0 22px 0 0;border:0;background:none;color:var(--ink);text-align:left;cursor:pointer;font:inherit}
.nx .go::after{content:"\203A";position:absolute;right:0;top:50%;transform:translateY(-50%);color:var(--ink2);font-size:24px}
.nx .r2{display:flex;align-items:center;gap:10px;height:66px}.nx .t{flex:1;min-width:0}
.nx .big{display:block;font-size:20px;font-weight:650;line-height:1.25;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.nx .what{display:block;font-size:15px;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.nx .go svg{flex:none}.note{font-size:13px;color:var(--ink2);margin:0 0 6px}
.nx .note{display:block;margin:2px 0 0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tiles{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin:0}
.tile{background:var(--page);border-radius:12px;padding:8px 10px;min-width:0}
.tile .k{font-size:12px;color:var(--ink2)}.tile .v{font-size:21px;font-weight:650;line-height:1.15;margin-top:2px;font-variant-numeric:tabular-nums}
.tile .v small{font-size:13px;font-weight:500;color:var(--ink2)}.tile .x{font-size:12px;color:var(--ink2);margin-top:1px}
.tile.w2{grid-column:span 2}.tile.w3{grid-column:span 3}.tile.plan .v{color:var(--ink2)}
.split{list-style:none;margin:6px 0 0;padding:0;font-size:13px}.split li{display:flex;justify-content:space-between;gap:8px;padding:2px 0}
.split li span:last-child{font-variant-numeric:tabular-nums;white-space:nowrap}.split li.apart{color:var(--ink2)}
/* the bar drawing of an exercise, with the stick's controls on it; every line under it has a fixed height */
.bara{margin:2px 0 4px}
.bw{position:relative;max-width:440px;margin:0 auto}
.flip{position:absolute;top:5%;transform:translateX(-50%);min-width:64px;height:40px;padding:0 12px;border-radius:19px;border:1.5px solid var(--acc);
 background:var(--bg);color:var(--acc);font:600 13.5px/1 system-ui,-apple-system,sans-serif;cursor:grab;white-space:nowrap;touch-action:pan-y;-webkit-user-select:none;user-select:none;-webkit-touch-callout:none}
.cap{font-size:13.5px;line-height:18px;height:36px;margin:2px 0 0;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;font-variant-numeric:tabular-nums}
.posl{display:flex;align-items:center;gap:6px;height:32px}
.pos{flex:1;min-width:0;font-size:13px;font-weight:600;margin:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-variant-numeric:tabular-nums}
.posl .ib{margin:0 -6px 0 0}
.sides{display:flex;align-items:center;gap:8px;margin:4px 0 2px}.sides small{color:var(--ink2);font-size:12.5px;line-height:1.25}
.sides .btn.on{background:var(--ink);color:var(--bg);border-color:var(--ink);font-weight:600}
.pos.unset{color:var(--acc)}
/* (2026-12-09, today-facts-fold) the exercise's settings: one quiet line, folded; open in place when tapped (or new) */
.fxl{display:flex;align-items:center;gap:10px;width:100%;min-height:44px;margin:4px 0 0;padding:4px 2px;border:0;border-top:1px solid var(--line);
 background:none;color:var(--ink2);font:inherit;font-size:13px;line-height:1.3;text-align:left;cursor:pointer}
.fxl .t{flex:1;min-width:0;overflow-wrap:anywhere}.fxl .c{flex:none;color:var(--acc);font-weight:600;font-size:13.5px}
.setup-note{font-size:13px;line-height:1.4;overflow-wrap:anywhere;margin:7px 0;color:var(--ink2)}
.nx .setup-note{display:block}
.machine,.fixrow label{display:block;font-size:13px;margin:10px 0 5px;text-align:left}
.machine input,.fixrow input,.fixrow select{display:block;min-width:0;width:100%;margin-top:4px;padding:9px;font:inherit;font-size:16px;background:var(--bg);color:var(--ink);border:1px solid var(--line);border-radius:8px}
.fixrow [hidden]{display:none}.fixrow .ctl{justify-content:flex-end;gap:12px}
.movement{cursor:auto;margin-block:6px}
.movement fieldset{margin:0;padding:0;border:0;min-width:0}
.movement legend{font-weight:650;padding:0;max-width:100%}
.movement summary{display:flex;align-items:center;min-height:44px;color:var(--acc);cursor:pointer}
.movement summary::after{content:" +";margin-left:6px}.movement details[open] summary::after{content:" −"}
.movement select,.movement input{min-height:44px}
.movement .clear{margin-right:auto;color:var(--bad)}
.dl:has([data-set-movement]){height:auto;flex-wrap:wrap}
.dl [data-set-movement]{min-height:44px}
.setplace{font-size:12px;margin:3px 8px 0;color:var(--ink2);overflow-wrap:anywhere}
.fixbtn{margin-left:auto;padding:4px;border:0;background:none;color:var(--acc);font:inherit;font-size:12px;cursor:pointer}
.fxo{border-top:1px solid var(--line);margin-top:4px;padding-top:6px}
.fxo .fxh{font-size:14.5px;font-weight:650;margin:4px 0 2px}.fxo .fxs{font-size:12.5px;color:var(--ink2);margin:0 0 6px}
.fxo{max-width:440px;margin-inline:auto}
.fxo .choices{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7px}
.fxo .choices.two{grid-template-columns:1fr 1fr}
.fxo .choices button{min-height:45px;padding:6px 2px;border-radius:10px;cursor:pointer;font:550 14px/1.25 system-ui;
 color:var(--ink);background:var(--bg);border:1px solid var(--line);touch-action:manipulation}
.fxo .choices button.on{background:var(--soft);border-color:var(--acc);box-shadow:inset 0 0 0 1px var(--acc);font-weight:650}
.fxo .choices.parts{grid-template-columns:.88fr 1.28fr 1fr}
.fxo .parts button{background:var(--page);border-color:var(--axis)}
.fxo .parts button.on{color:var(--acc-ink);background:var(--acc)}
.fxo .choices svg{display:block;width:42px;height:25px;margin:1px auto 5px;fill:none;stroke:currentColor;stroke-linecap:round;stroke-linejoin:round;stroke-width:2.5}
.fxo .device{stroke:none;fill:var(--acc)}.fxo .on .device{fill:currentColor}
.fxo .q{margin:12px 0 7px;font-weight:650;font-size:16px}.fxo .posl .q{margin:0;font-size:18px}
.fxo .posl{height:auto;justify-content:space-between;margin:6px 0}
.fxo .bw{margin-top:12px}
.fxo .pos{white-space:normal;display:block;margin:4px 0 8px;text-align:center}
.fxo .more{border-top:1px solid var(--line);margin-top:12px}
.fxo .more summary{padding:12px 0;font-size:14px;color:var(--ink2);cursor:pointer;min-height:44px}
.fxo .fxd .btn{width:100%;min-height:46px;margin-top:6px;font-size:16px}
.fxo .adjust,.fxo .pause{min-height:44px;min-width:44px;border:0;background:none;cursor:pointer;color:var(--acc);font:600 14px system-ui;padding:0}
.fxo .motion{position:relative;margin:12px 0 0;background:var(--page);border-radius:12px;overflow:hidden}
.fxo .motion>svg{width:100%;display:block;color:var(--ink2)}
.fxo .motion p{margin:0;padding:0 6px 10px;text-align:center;font-weight:600;font-size:14px}
.fxo .pause{position:absolute;top:0;right:0;color:var(--ink2)}
.fxo .ride{transform:translateY(var(--start));animation:rep 4.2s ease-in-out infinite}
@keyframes rep{0%,12%,96%,100%{transform:translateY(var(--start))}46%,61%{transform:translateY(var(--end))}}
.fxo .cue{animation:cue 4.2s ease-in-out infinite}
@keyframes cue{0%,51%,97%,100%{opacity:1}62%,86%{opacity:0}}
.fxo .paused .ride,.fxo .paused .cue{animation-play-state:paused}
@media(prefers-reduced-motion:reduce){.fxo .ride,.fxo .cue{animation:none}.fxo .pause{display:none}}
@media(max-width:370px){.fxo .q{font-size:14px}.fxo .choices{gap:5px}.fxo .choices button{font-size:13px}.fxo .parts button{font-size:12px}}
svg.bar{width:100%;height:auto;display:block;touch-action:pan-y;-webkit-user-select:none;user-select:none;-webkit-touch-callout:none}
/* set rows: a planned row and a done row each have ONE fixed height; nothing opens inside a row */
.rows{list-style:none;margin:4px 0 0;padding:0}
.row{position:relative;border-top:1px solid var(--line);height:53px;overflow:hidden;cursor:pointer;-webkit-tap-highlight-color:transparent}
.row.done{height:139px}.row:first-child{border-top-color:transparent}
/* Let the full variation and note wrap, even on a narrow phone. */
.row.hn,.row.done.hn{height:auto}
.row.done:has([data-set-movement]){height:auto}
.variation{display:block;font-size:13px;font-weight:600;line-height:1.35;overflow-wrap:anywhere}
.row .variation{margin:0 8px 8px}.nx .variation{margin-top:3px}
.rn{margin:0;padding:0 8px 8px 8px;font-size:12.5px;line-height:1.35;color:var(--ink2);white-space:pre-line;overflow-wrap:anywhere;word-break:break-word}
.rh{display:grid;grid-template-columns:minmax(84px,1fr) minmax(0,1.15fr) minmax(84px,1fr);align-items:center;column-gap:8px;height:52px;padding:0 4px 0 8px;outline-offset:-2px}
.lb{min-width:0;font-size:12.5px;color:var(--ink2);line-height:1.25;white-space:nowrap;overflow:hidden}
.lb b{display:block;color:var(--ink);font-size:14px;font-weight:600;overflow:hidden;text-overflow:ellipsis}
.pl{flex:1;min-width:0;line-height:1.25}.pl .w1{display:block;font-size:15px;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pl .w2{display:block;font-size:12.5px;color:var(--ink2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pt{min-width:0;height:44px;display:flex;align-items:center}
.row.todo .pl .w1{color:var(--ink2)}
.row.isnext{background:var(--soft)}.row.isnext .lb span{color:var(--acc);font-weight:600}
.row.sel{box-shadow:inset 4px 0 0 var(--acc)}.row.sel .lb b{color:var(--acc)}
.dn{display:flex;align-items:stretch;gap:8px;height:58px;padding:0 4px 4px 8px}
.dn .sp{flex:none;width:84px;display:flex;align-items:flex-end}
.dn .tx{flex:1;min-width:0;font-size:12.5px;line-height:15px;color:var(--ink2);font-variant-numeric:tabular-nums;display:flex;flex-direction:column}
.dn .ln{display:flex;align-items:center;gap:6px;height:15px}.dn .ln.top{height:19px}.dn .ln.end,.dn .ln.big{flex:1;height:auto;align-items:flex-end}
.dn .ln .l{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.dn b{color:var(--ink);font-weight:600}
.dn .r{flex:none;font-size:11.5px;white-space:nowrap}
.rp{flex:none;font-size:13.5px;font-weight:600;text-decoration:none;display:inline-flex;align-items:center;height:24px;padding-left:6px;white-space:nowrap}
.askb{display:inline-flex;align-items:center;height:32px;padding:0 12px;border-radius:16px;border:0;background:var(--acc);color:var(--acc-ink);font:600 13px/1 system-ui,-apple-system,sans-serif;cursor:pointer;white-space:nowrap}
.chg{flex:none;height:22px;padding:0 8px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--ink);font-size:11.5px;cursor:pointer}
.spark{display:flex;align-items:flex-end;gap:2px;height:34px;width:84px;overflow:hidden}.spark i{display:block;flex:1 1 0;max-width:7px;min-width:2px;background:var(--c1);border-radius:2px 2px 0 0;opacity:.85}
.spark i.p{background:transparent;border:1px dashed var(--c1);opacity:1}
.sn{font-size:12.5px;color:var(--ink2);font-variant-numeric:tabular-nums}.sn b{color:var(--ink);font-weight:600}
.askrow{list-style:none;margin:0 0 8px;padding:10px 12px;border-radius:10px;background:var(--soft);font-size:14px}
.askrow p{margin:0 0 8px}.askrow small{color:var(--ink2)}
/* (2026-12-09, delete-set) Delete: small, under the row's numbers, at the left (away from Replay and from "How many
   reps?"); a tap asks once, in the page; the day's deleted sets fold under one line at the foot of its sets */
.dl{display:flex;align-items:center;height:28px;padding:0 4px 0 8px}
.delb{font:inherit;font-size:12px;min-height:28px;padding:0 6px;margin-left:-6px;border:0;background:none;color:var(--bad);cursor:pointer}
.delq{background:var(--bg);border:1px solid var(--line)}
.btn.bad{color:var(--bad);font-weight:600}
ul.dlist{list-style:none;margin:0;padding:0}ul.dlist li{display:flex;align-items:center;gap:10px;padding:8px 0;border-top:1px solid var(--line)}
ul.dlist li:first-child{border-top:0}ul.dlist .t{flex:1;min-width:0;font-size:14px}ul.dlist small{display:block;color:var(--ink2);font-size:12.5px}
.ctl{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.btn{font:inherit;font-size:14px;min-height:44px;padding:4px 14px;border-radius:10px;border:1px solid var(--line);background:var(--bg);color:var(--ink);cursor:pointer}
.btn.pri{background:var(--acc);border-color:var(--acc);color:var(--acc-ink);font-weight:600}.btn.sm{min-height:36px;font-size:13px;padding:2px 10px}
.btn:disabled{opacity:.45}
.step{display:inline-flex;align-items:center;border:1px solid var(--line);border-radius:10px;background:var(--bg)}
.step button{width:44px;height:44px;border:0;background:none;color:var(--ink);font-size:20px}.step output{min-width:30px;text-align:center;font-weight:650;font-variant-numeric:tabular-nums}
.fine{font-size:12.5px;color:var(--ink2);margin:6px 0 0}
.plates{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0}.plates button{min-width:52px;min-height:40px;border-radius:20px;border:1px solid var(--line);background:var(--bg);color:var(--ink);font-size:13.5px;display:inline-flex;align-items:center;gap:6px;padding:0 10px}
.plates button i{display:inline-block;width:7px;height:18px;border-radius:2px}
.plates button.on{background:var(--ink);color:var(--bg);border-color:var(--ink)}
.est{margin-top:10px;padding-top:10px;border-top:1px solid var(--line)}.est .v{font-size:17px;font-weight:650;margin:0}.est .v small{font-size:13px;font-weight:500;color:var(--ink2)}
details.fold{background:var(--bg);border:1px solid var(--line);border-radius:14px;margin:12px 0}
details.fold>summary{cursor:pointer;font-weight:650;font-size:15px;padding:12px;min-height:44px;list-style:none;display:flex;justify-content:space-between;gap:8px}
details.fold>summary small{font-weight:500;color:var(--ink2);font-size:13px}
details.fold>summary::after{content:"+";color:var(--ink2);font-weight:400;font-size:20px;line-height:1}details.fold[open]>summary::after{content:"\2212"}
details.fold>div{padding:0 12px 12px}details.fold p{font-size:13px;color:var(--ink2);margin:0 0 8px}
.err{position:fixed;left:12px;right:12px;bottom:calc(12px + env(safe-area-inset-bottom));background:var(--ink);color:var(--bg);border-radius:10px;padding:10px 12px;font-size:14px;z-index:20}
.empty{color:var(--ink2);font-size:14px;margin:6px 0}
/* (2026-12-09, coach-signin) Coach apps: the code, the sentence to give an app, the connections */
details.fold p.cc,.cc{font:650 34px/1.1 ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.06em;text-align:center;margin:6px 0 8px;color:var(--ink);font-variant-numeric:tabular-nums}
.ccb{display:grid;grid-template-columns:1fr 1fr;gap:8px}.ccb .btn{width:100%;display:flex;align-items:center;justify-content:center;text-decoration:none}
.say{background:var(--page);border-radius:10px;padding:10px 12px;font-size:14px;color:var(--ink);margin:4px 0 8px}
.prof{list-style:none;margin:4px 0 0;padding:0}.prof li{border-top:1px solid var(--line);padding:10px 0}.prof li:first-child{border-top:0}
.prof b{display:block;font-size:15px}.prof small{color:var(--ink2);font-size:12.5px;display:block;margin-bottom:4px}
.prof .ptx{font-size:14px;line-height:1.4;color:var(--ink);white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;margin:0}
.prof .pex{font-size:13px;color:var(--ink2);margin:0}
.conns{list-style:none;margin:6px 0 0;padding:0}.conns li{border-top:1px solid var(--line);padding:10px 0}.conns li:first-child{border-top:0}
.conns b{display:block;font-size:15px}.conns small{color:var(--ink2);font-size:12.5px;display:block;margin-bottom:6px}
details.fold h3{margin:14px 0 4px}
p.np{font-size:17px;margin:0 0 4px}#noplan details.fold{margin:12px 0 0}ul.prog small.rule{margin-top:3px;color:var(--ink)}
.plan-warning{border-left:4px solid #ba6500;background:#fff3db;color:#733b00;overflow-wrap:anywhere}
.plan-warning h2{font-size:17px;margin:0 0 6px}.plan-warning p{margin:6px 0}
.plan-warning ul{padding-left:20px;margin:6px 0;font-size:14px}
@media(prefers-color-scheme:dark){.plan-warning{border-color:#ffb950;background:#362710;color:#ffda99}}
/* (2026-12-11, connect-simpler) a coach app's sign-in waiting, at the top of the page */
.card.wait{border:2px solid var(--acc)}.wait h2{font-size:17px;margin:0 0 4px}
.wait ul{list-style:none;margin:6px 0 0;padding:0}.wait li{border-top:1px solid var(--line);padding:10px 0 0;margin-top:10px}.wait li:first-child{border-top:0;margin-top:0;padding-top:0}
.wait b.app{display:block;font-size:16px}.wait small{display:block;color:var(--ink2);font-size:13px;margin:2px 0 8px}
.wait .wn{background:#fff4dc;color:#8a5a00;border-radius:10px;padding:8px 10px;font-size:13.5px;margin:0 0 8px}
@media (prefers-color-scheme:dark){.wait .wn{background:#2e2410;color:#f0c46a}}
.wait .ccb .btn{min-height:48px;font-size:15px}.wait .nb{font-variant-numeric:tabular-nums;font-weight:650;color:var(--ink)}
details.sub{margin:6px 0 0;border-top:1px solid var(--line)}details.sub>summary{cursor:pointer;font-size:14px;font-weight:600;padding:10px 0;min-height:44px;list-style:none;display:flex;justify-content:space-between}
details.sub>summary::after{content:"+";color:var(--ink2);font-weight:400;font-size:18px;line-height:1}details.sub[open]>summary::after{content:"\2212"}
@media(max-width:360px){.lb,.dn .sp,.spark{width:72px}.pt{width:76px}}
"""

# The standalone page keeps its original navigation and has no signed-in History route.
EXERCISE_HEADING = r"""head('exercise','ex-'+e.key,e.name,'','<span class="cnt">'+esc(cnt)+'</span>')"""
DAY_HEADER = r"""let h='<div class="top"><a href="/replay/">‹ All sets</a>'+(M.is_today?'':'<a href="/today">Today ›</a>')+'</div>';
  h+='<h1>'+(M.is_today?'Today':esc(niceDay(M.day,true)))+'</h1><p class="when">'+(M.is_today?esc(niceDay(M.day,true)):M.future?'Planned, not done yet':'A training day')+'</p>';
  h+='<nav class="days" aria-label="Other training days">'+(M.prev?(M.prev===M.today?'<a href="/today">‹ Today</a>':'<a href="/today?day='+M.prev+'">‹ '+esc(niceDay(M.prev))+'</a>'):'<span>no earlier day</span>')+(M.next?(M.next===M.today?'<a href="/today">Today ›</a>':'<a href="/today?day='+M.next+'">'+esc(niceDay(M.next))+' ›</a>'):'<span>no planned day ahead</span>')+'</nav>';
  h+='<p class="fresh">'+esc(M.plan.short||M.plan.words)+'</p>';
  h+=planWarning();
  if(!M.planned_any&&!M.plan.issue_count)h+=noPlan();
  h+=waitingCard();
  h+=notesCard();
  if(M.pending&&M.pending.length)h+='<section class="card" role="status"><h2>Received</h2>'+
    M.pending.map(s=>'<p>'+esc(s.time)+' · '+esc(s.exercise||'Set')+' · Syncing…</p>').join('')+'</section>';
  if(!M.plan.issue_count)h+=nextCard();
  if(M.figures.sets||M.planned_any)h+='<section class="card" id="figs">'+head('figures','figs',figTitle(),M.figures.sets?(M.is_today?W.figures.sub:W.figures.sub_past):M.future?W.figures.sub_ahead:W.figures.sub_plan)+figures()+'</section>';
"""

USB_LABEL = r"""  s+='<text x="'+(dir>0?x0+L+3:x0-3)+'" y="'+(y0+H*0.7)+'" text-anchor="'+(dir>0?'start':'end')+'" font-size="8.5" fill="'+css('--ink2')+'">USB</text></g>';
"""

PLATE_RECTS = r"""function plateRects(side,sd,ink){let o='',x=COLLAR_X(sd);const labs=[];
  runs(side).forEach(r=>{const t=(TH[r.p]||2)*CM,h=(DI[r.p]||20)*CM;const xs=x;
    for(let i=0;i<r.n;i++){const x0=sd>0?x:x-t;o+='<rect x="'+x0+'" y="'+(BY-h/2)+'" width="'+t+'" height="'+h+'" rx="1.2" fill="'+pcol(r.p)+'" stroke="'+pline()+'" stroke-width="0.6"/>';x+=sd*t;}
    labs.push([(xs+x)/2,(r.n>1?r.n+'×':'')+g(r.p)]);});
  // labels under the plates, nudged apart
  let lx=sd>0?-1e9:1e9;labs.forEach(([px,t])=>{const wd=Math.max(19,t.length*6.2+5);const q=sd>0?Math.max(px,lx+wd):Math.min(px,lx-wd);
    o+='<text x="'+q+'" y="'+(BY+45*CM/2+13)+'" text-anchor="middle" font-size="10.5" fill="'+ink+'" font-weight="600">'+t+'</text>';lx=q;});return o;}
"""

JS_TEMPLATE = r"""
let M=__DATA__;const W=__WORDS__,ABOUT=__ABOUT__,FL=__FACTLINE__;
const $=id=>document.getElementById(id);
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const g=x=>x==null?'':String(+(+x).toFixed(2));
const U=()=>M.settings.unit;
const css=n=>getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const dark=()=>matchMedia('(prefers-color-scheme: dark)').matches;
const ui={sel:{},info:{},ask:{},folds:{},endq:{},fx:{},endc:{},code:null,del:{},answered:null,fix:{},machines:{}};       // what the person has chosen or opened, kept across a refresh
const W2=(t)=>t.replace(/\{unit\}/g,U());
function infoHtml(k){const w=W[k];return['How to read it','What to look for','Details'].map((h,j)=>'<h4>'+h+'</h4><p>'+esc(W2(w[['read','look','do'][j]]))+'</p>').join('');}
function ibtn(id,label){const open=ui.info[id];return '<button class="ib" data-info="'+id+'" aria-expanded="'+(open?'true':'false')+'" aria-controls="info-'+id+'" aria-label="How to read: '+esc(label)+'"><span>i</span></button>';}
function ipanel(k,id){return '<div class="info" id="info-'+id+'"'+(ui.info[id]?'':' hidden')+'>'+infoHtml(k)+'<button class="ic" data-close="'+id+'">Close</button></div>';}
function head(k,id,title,sub,after){const w=W[k],t=title!=null?title:w.title;
  return '<div class="ch"><div><h2>'+esc(t)+(after||'')+'</h2>'+(sub!==''?'<p class="cs">'+esc(sub!=null?sub:w.sub)+'</p>':'')+'</div>'+ibtn(id,t)+'</div>'+ipanel(k,id);}
function subHead(k,id,sub){const w=W[k];
  return '<div class="ch"><div><h3>'+esc(w.title)+'</h3><p class="cs">'+esc(sub!=null?sub:w.sub)+'</p></div>'+ibtn(id,w.title)+'</div>'+ipanel(k,id);}
function niceDay(d,long){const t=new Date(d+'T12:00:00');return t.toLocaleDateString('en-US',long?{weekday:'long',day:'numeric',month:'long',year:'numeric'}:{weekday:'short',day:'numeric',month:'short'});}
// M is always a confirmed day. Only the exercise controls preview unconfirmed choices.
// Replay the remaining taps after each answer, including when an earlier save fails.
const writes=[];
let revision=0;
function ex(k){
  const saved=M.exercises.find(e=>e.key===k);
  if(!saved)return;
  const edits=writes.filter(w=>w.key===k);
  if(!edits.length)return saved;
  const e={...saved,saving:true,asked:true};
  for(const {path,body:b} of edits){
    if(path==='/today/placement'){
      if(e.on!==b.on){e.concentric='up';e.concentric_stated=false;}
      e.on=b.on;
      e.placement={...e.placement,...b};
      if(!isMachine(e.on))delete e.placement.machine;
    }else if(path==='/today/sides')e.sides=b.on;
    else if('machine' in b)e.placement={...e.placement,machine:b.machine};
    else if(b.starts)e.starts=b.starts;
    else if('concentric' in b){e.concentric=b.concentric||'up';e.concentric_stated=!!b.concentric;}
  }
  e.loadingChanged=e.on!==saved.on;
  const parts=[e.placement?FL.on[e.on]:FL.on_unsaid];
  if(e.placement?.machine)parts.push(e.placement.machine);
  if(moves(e.on))parts.push(e.concentric_stated?FL.conc[e.concentric]:FL.conc_unsaid);
  parts.push(FL.starts[e.starts]||FL.starts_unsaid,FL.sides[!!e.sides]);
  e.facts_line=parts.join(' · ');
  return e;
}
function wText(w,body){return w==null?'no weight':body?(w>0?'+'+g(w)+' '+U():'body weight'):g(w)+' '+U();}
function planText(w,r,body){return wText(w,body)+(r?' × '+r:'');}
function rowName(r){if(r.kind==='extra')return 'Extra';if(r.kind==='warm')return 'Warm-up'+(r.sets>1?' '+r.set_no+'/'+r.sets:'');return 'Set '+r.set_no+' of '+r.sets;}
function isNext(e,r){const n=M.next_set;return n&&n.key===e.key&&n.item===r.item&&n.set_no===r.set_no&&!r.done;}
// (2026-12-11, today-row-notes) a plan row's note: in the card in full, once per plan row (under its first set) and also
// under the next set when that is a later set of the row; an extra line has none. A note that is only the word that
// marks the row a warm-up (the sheet's "warm-up") says nothing the row's name does not, so it is not repeated.
function noteText(t){t=String(t||'').trim();return t&&!/^warm[- ]?ups?[\s.:!]*$/i.test(t)?t:'';}
function rowNote(e,r){if(r.kind==='extra')return '';const t=noteText(r.note);return t&&(r.set_no===1||isNext(e,r))?t:'';}
function variationText(r){
  // A completed set may belong to an earlier plan. Only display its own saved prescription.
  if(!r.done)return r.variation||'';
  const p=r.done.planned_variation,a=r.done.actual_variation;
  return [p&&p!==a?'Planned '+p:'',a?'Confirmed '+a:''].filter(Boolean).join(' · ');
}
function slotId(e,r){return r.kind==='extra'?'s-'+r.done.rec:'p-'+e.key+'-'+r.item+'-'+r.set_no;}
// ---------------------------------------------------------------- plates: one colour and one height per size, everywhere
const PC={55:['#d33b30','#ef5b4f'],45:['#2467d1','#5a95f2'],35:['#d9a400','#f0c63a'],25:['#2e9a48','#4cbd66'],15:['#1d1d1f','#050505'],
  10:['#9aa1ab','#b9bfc8'],5:['#5b6068','#7d838c'],2.5:['#5b6068','#7d838c'],1.25:['#5b6068','#7d838c']};
const pcol=p=>(PC[p]||['#777','#999'])[dark()?1:0];
const pline=()=>dark()?'rgba(255,255,255,.35)':'rgba(0,0,0,.3)';
const MH={55:34,45:32,35:28.5,25:24.5,15:21,10:19,5:15.5,2.5:12.5,1.25:10};     // small drawing: height by size (px)
function runs(ps){const o=[];(ps||[]).forEach(p=>{const l=o[o.length-1];if(l&&l.p===p)l.n++;else o.push({p:p,n:1});});return o;}
function sideWords(ld){if(ld.state==='machine')return ld.words;const body=ld.on==='body',ps=body?ld.plates:ld.side;
  return (body?'Added: ':'One side: ')+runs(ps).map(r=>(r.n>1?r.n+' × ':'')+g(r.p)).join(', ')+(ld.short>0?'; '+g(ld.short)+' '+U()+' short':'');}
// the plates for ONE side, largest first, in a box of a fixed size (a long loading is drawn smaller, never taller)
function plateMini(ld,sc,cw){sc=sc||1;cw=cw||84;const H=44,cy=17,ink=css('--ink'),ink2=css('--ink2'),st=css('--steel');
  const box=(vw,body,aria)=>'<svg class="pm" width="'+Math.round(cw*sc)+'" height="'+Math.round(H*sc)+'" viewBox="0 0 '+vw+' '+H+'" preserveAspectRatio="xMinYMid meet" role="img" aria-label="'+esc(aria)+'">'+body+'</svg>';
  const word=(t,x)=>'<text x="'+(x||2)+'" y="'+(cy+4)+'" font-size="11.5" fill="'+ink2+'">'+esc(t)+'</text>';
  if(!ld||ld.state==='none')return box(cw,word('no weight'),'No weight given');
  if(ld.state==='below')return box(cw,word('below bar'),ld.words);
  if(ld.state==='machine')return box(cw,word('machine'),ld.words);
  const body=ld.on==='body',ps=body?ld.plates:ld.side;
  if(body&&!ps.length)return box(cw,word(ld.state==='body0'?'body weight':'no plate'),ld.words);
  let o='',x=body?1:7;
  if(!ps.length)return box(cw,'<rect x="0" y="'+(cy-7)+'" width="4" height="14" rx="1" fill="'+st+'"/><line x1="4" y1="'+cy+'" x2="14" y2="'+cy+'" stroke="'+st+'" stroke-width="3"/>'+word('bar only',18),ld.words);
  runs(ps).forEach(r=>{const lab=(r.n>1?r.n+'×':'')+g(r.p),lw=lab.length*6.4,pw=r.n*9+(r.n-1)*1.5,slot=Math.max(pw,lw);let px=x+(slot-pw)/2;const h=MH[r.p]||14;
    for(let i=0;i<r.n;i++){o+='<rect x="'+px+'" y="'+(cy-h/2)+'" width="9" height="'+h+'" rx="2" fill="'+pcol(r.p)+'" stroke="'+pline()+'" stroke-width="0.8"/>';px+=10.5;}
    o+='<text x="'+(x+slot/2)+'" y="'+(H-2)+'" text-anchor="middle" font-size="10.5" font-weight="600" fill="'+ink+'">'+lab+'</text>';x+=slot+4;});
  if(ld.short>0){const lab='+'+g(ld.short),slot=Math.max(9,lab.length*6.4);
    o+='<rect x="'+(x+(slot-9)/2)+'" y="'+(cy-6)+'" width="9" height="12" rx="2" fill="none" stroke="'+ink2+'" stroke-dasharray="2 1.5"/><text x="'+(x+slot/2)+'" y="'+(H-2)+'" text-anchor="middle" font-size="10.5" font-weight="600" fill="'+ink2+'">'+lab+'</text>';x+=slot+3;}
  const bar=body?'':'<rect x="0" y="'+(cy-7)+'" width="4" height="14" rx="1" fill="'+st+'"/><line x1="4" y1="'+cy+'" x2="'+(x-1)+'" y2="'+cy+'" stroke="'+st+'" stroke-width="3"/>';
  return box(Math.max(cw,x),bar+o,sideWords(ld));}
// ---------------------------------------------------------------- set rows (a planned row and a done row each have one fixed height)
function markLines(s){const sl='slowed <b>'+(s.slowed!=null?Math.round(s.slowed)+' %':'–')+'</b>';if(!(s.limit>0))return [sl,'no slowdown mark'];
  return [sl+' · mark '+g(s.limit)+' %',s.past?'past the mark at rep '+g(s.past):'within the mark'];}
function spark(s){const m=(s.means||[]).filter(x=>x[1]!=null);if(!m.length)return '';const top=Math.max(0.05,...m.map(x=>x[1]));
  return '<div class="spark" aria-hidden="true">'+m.map(x=>'<i class="'+(x[2]?'p':'')+'" style="height:'+Math.max(3,Math.round(34*x[1]/top))+'px"></i>').join('')+'</div>';}
function fromPlan(s){return !s.actual&&s.source==='plan';}
// (2026-12-08, lift-sides) a set of an exercise done one side at a time: its count is a count a side ("7 a side")
function aSide(r){return r.length===2&&r[0]===r[1]?g(r[0])+' a side':r.join('+');}
function repsShort(s){if(s.sides)return aSide(s.runs&&s.runs.length>1?s.runs:s.sides);if(s.actual)return s.actual;return s.reps==null?'?':g(s.reps);}
function runsOf(s){if(s.runs&&s.runs.length>1)return s.runs.slice();return [s.reps==null?0:s.reps];}
function cntText(s){return s.sides?repsShort(s):runsOf(s).join('+');}
// the Change control: one number a side when the sides are equal (saved as that number: a count a side)
function startV(s){const r=runsOf(s);return s.sides&&r.length===2&&r[0]===r[1]?[r[0]]:r;}
function rowHtml(e,r){const id=slotId(e,r),s=r.done,nx=isNext(e,r),sel=shownId(e)===id,body=e.on==='body',ld=M.loads[r.load];
  const canEditMovement=s?.exercise&&'movement' in s;
  const w=s&&s.weight!=null?s.weight:r.weight;
  const state=s?(s.time||'done'):nx?'next':(M.is_today||M.future?'to do':'not done');
  const w1=s?wText(w,body)+' × '+esc(repsShort(s)):esc(planText(w,r.reps,body)),rn=rowNote(e,r),v=variationText(r);
  let w2=[];if(s){if(fromPlan(s))w2.push('from the plan');else{if(r.kind==='extra')w2.push('not in the plan');else if(r.reps)w2.push('plan '+r.reps);if(s.actual)w2.push('your count');else if(s.source==='none')w2.push('no count yet');}}
  let h='<li class="row '+(s?'done':'todo')+(nx?' isnext':'')+(sel?' sel':'')+(rn||v||s?.setup?' hn':'')+'" id="'+id+'" data-ex="'+esc(e.key)+'"'+(s?' data-rec="'+esc(s.rec)+'"':'')+'>'+
    '<div class="rh" role="button" tabindex="0" aria-pressed="'+(sel?'true':'false')+'" aria-label="'+esc(rowName(r)+(v?', '+v:'')+', '+w1.replace(/<[^>]+>/g,'')+': show on the bar')+'">'+
    '<span class="lb"><b>'+esc(rowName(r))+'</b><span>'+esc(state)+'</span></span>'+
    '<span class="pl"><span class="w1">'+w1+'</span>'+(w2.length?'<span class="w2">'+esc(w2.join(' · '))+'</span>':'')+'</span>'+
    '<span class="pt">'+plateMini(ld)+'</span></div>'+(v?'<span class="variation">'+esc(v)+'</span>':'')+(rn?'<p class="rn">'+esc(rn)+'</p>':'');
  if(s){const sp=s.best!=null?'best <b>'+s.best.toFixed(2)+'</b> · last <b>'+(s.last!=null?s.last.toFixed(2):'–')+'</b> m/s':'no speeds';
    const ln=(a,b,c)=>'<div class="ln'+(c?' '+c:'')+'"><span class="l">'+a+'</span>'+(b||'')+'</div>';
    const rp=s.replay?'<a class="rp" href="'+esc(s.replay)+'">Replay ›</a>':'<span class="r">replay soon</span>';
    const ml=markLines(s);let tx=ln(sp,(s.actual||fromPlan(s))&&!s.ask?'<button class="chg" data-change="'+esc(s.rec)+'">Change</button>':'','top');
    if(s.ask)tx+=ln('<button class="askb" data-ask="'+esc(s.rec)+'" aria-expanded="'+(ui.ask[s.rec]&&ui.ask[s.rec].show?'true':'false')+'">How many reps? ›</button>',rp,'big');
    else tx+=ln(ml[0],s.doubtful?'<span class="r">speeds doubtful</span>':'')+ln(ml[1],rp,'end');
    if(s.ask&&s.doubtful)tx=tx.replace('m/s</span>','m/s · doubtful</span>');
    h+='<div class="dn"><div class="sp">'+spark(s)+'</div><div class="tx">'+tx+'</div></div>';
    if(s.setup)h+='<p class="setplace">'+esc(setupLine(s.setup))+'</p>';
    h+='<div class="dl"><button class="delb" data-del="'+esc(s.rec)+'" aria-expanded="'+(ui.del[s.rec]?'true':'false')+'" aria-label="Delete this set ('+esc(rowName(r))+')">Delete</button>'+
      (canEditMovement?'<button class="fixbtn" data-set-movement aria-expanded="false" aria-label="Movement · This set only · '+esc(rowName(r))+' · '+esc(s.time)+'">Movement</button>':'')+
      (s.exercise?'<button class="fixbtn" data-fix="'+esc(s.rec)+'" aria-expanded="'+!!ui.fix[s.rec]+'">Correct this setup</button>':'')+'</div>';}
  h+='</li>';
  if(s&&ui.fix[s.rec])h+=fixRow(s);
  if(s&&ui.ask[s.rec]&&ui.ask[s.rec].show)h+=askRow(s);
  if(s&&ui.del[s.rec])h+=delRow(s);
  return h;}
// (2026-12-09, delete-set) the one question before a delete, in the page (no browser dialog); Keep changes nothing
function delRow(s){const k=s.rec;return '<li class="askrow delq" id="del-'+esc(k)+'"><p><b>Delete this set?</b> It leaves your log and your coach no longer sees it. You can put it back.</p><div class="ctl">'+
  '<button class="btn bad" data-delyes="'+esc(k)+'">Delete</button><button class="btn" data-delno="'+esc(k)+'">Keep</button></div></li>';}
function deletedFold(){const d=M.deleted||[];if(!d.length)return '';
  return '<details class="fold" data-fold="deleted" id="deleted"'+(ui.folds.deleted?' open':'')+'><summary>'+d.length+' deleted</summary><div><ul class="dlist">'+d.map(x=>
    '<li><span class="t">'+esc((x.time?x.time+' · ':'')+(x.exercise||'No exercise name'))+'<small>'+esc((x.weight!=null?g(x.weight)+' '+U():'no weight')+' × '+(x.actual||(x.reps!=null?g(x.reps):'?'))+(x.by?' · deleted '+x.by:''))+'</small></span>'+
    '<button class="btn sm" data-restore="'+esc(x.rec)+'">Put back</button></li>').join('')+'</ul></div></details>';}
// "How many reps did you do?": the one thing that opens under a row, and only when the person asks for it
function askRow(s){const k=s.rec,a=ui.ask[k],shown=cntText(s);let h='<li class="askrow" id="ask-'+esc(k)+'">';
  // (2026-12-13, maths-does-not-count) never a number from the maths: the plan's count (the hard case) or none
  if(s.ask&&s.hard){h+='<p><b>The plan said '+esc(shown)+', but the movement does not show '+esc(shown)+' clearly. How many did you do?</b></p><div class="ctl">'+
      '<button class="btn pri" data-yes="'+esc(k)+'">'+esc(shown)+'</button><button class="btn" data-other="'+esc(k)+'" aria-expanded="'+(a.open?'true':'false')+'">Another number</button><button class="btn" data-shut="'+esc(k)+'">Close</button></div>';}
  else if(s.ask){h+='<p><b>How many reps did you do?</b><br><small>This set has no count yet.</small></p><div class="ctl"><button class="btn" data-shut="'+esc(k)+'">Close</button></div>';}
  else if(fromPlan(s)){
    h+='<p><b>Change the count</b><br><small>'+esc(s.sides?aSide(s.sides):g(s.reps)+' reps')+', from the plan: taken as done because no other count was given. Save the number you really did.</small></p><div class="ctl"><button class="btn" data-shut="'+esc(k)+'">Close</button></div>';}
  else{const an=s.answered,src=an&&{'on the stick':'on the stick','on the Today page':'here','the coach (correct_set)':'to your coach','typed in the sheet':'in the sheet'}[an.source];
    h+='<p><b>Change the count</b><br><small>You said '+esc(s.actual)+(src?' ('+src+(an.at?', '+esc(an.at.slice(11)):'')+')':'')+(an&&an.replaced?'; it replaced '+esc(an.replaced):'')+'. The later answer wins.</small></p><div class="ctl"><button class="btn" data-shut="'+esc(k)+'">Close</button></div>';}
  if(a.open)h+=stepper(k,a);return h+'</li>';}
function stepper(k,a){const one=a.side&&a.v.length===1;return '<div class="ctl" style="margin-top:8px">'+a.v.map((v,j)=>'<span class="step" aria-label="'+(a.v.length>1?'side '+(j+1):one?'reps a side':'reps')+'"><button data-dec="'+esc(k)+'" data-j="'+j+'" aria-label="one fewer">−</button><output>'+v+'</output><button data-inc="'+esc(k)+'" data-j="'+j+'" aria-label="one more">+</button></span>').join('<span>+</span>')+(one?'<span>a side</span>':'')+
  '<button class="btn pri" data-save="'+esc(k)+'">Save '+esc(a.v.join('+')+(one?' a side':''))+'</button></div>';}
// which row the exercise's bar shows: the one tapped; else the exercise's next set; else, all done, its last working set
function shownId(e){const ids=e.rows.map(r=>slotId(e,r));if(ui.sel[e.key]&&ids.includes(ui.sel[e.key]))return ui.sel[e.key];
  let ld=-1;e.rows.forEach((r,i)=>{if(r.done)ld=i;});
  let r=e.rows.find(r=>isNext(e,r))||e.rows.find((r,i)=>i>ld&&!r.done&&r.kind!=='extra');
  if(!r&&ld<0)r=e.rows[0];
  if(!r){const wk=e.rows.filter(r=>r.kind==='work'&&r.done);r=wk.length?wk[wk.length-1]:e.rows[e.rows.length-1];}
  return r?slotId(e,r):null;}
// the coach's live notes: what earlier coaches left, each with its end, and a way to end one
function noteLi(n,about){const q=ui.endq[n.id];return '<li id="note-'+esc(n.id)+'"><p>'+esc(n.text)+'</p><small>'+(about&&n.exercise?'About '+esc(n.exercise)+'. ':'')+'Written '+esc(n.written)+'. Ends: '+esc(n.ends)+'.</small>'+
  (n.id?'<div class="ctl">'+(q?'<button class="btn sm" data-endyes="'+esc(n.id)+'">End this note</button><button class="btn sm" data-endno="'+esc(n.id)+'">Keep it</button>':'<button class="btn sm" data-endnote="'+esc(n.id)+'">End…</button>')+'</div>':'')+'</li>';}
function notesCard(){if(!M.is_today||!M.notes||!M.notes.length)return '';return '<section class="card" id="notes"><h2>Notes for the coach</h2><p class="fresh" style="margin:4px 0 0">Left by a coach (or typed in the sheet\'s Notes tab) for the next one. A note ends by itself; end it here when it no longer holds.</p><ul class="notes">'+M.notes.map(n=>noteLi(n,true)).join('')+'</ul></section>';}
function exNotes(e){return e.notes&&e.notes.length?'<ul class="notes in" aria-label="Notes about '+esc(e.name)+'">'+e.notes.map(n=>noteLi(n,false)).join('')+'</ul>':'';}
function exerciseCard(e){const planned=e.rows.filter(r=>r.kind!=='extra'),nx=e.rows.filter(r=>r.kind==='extra').length;
  const nd=planned.filter(r=>r.done).length;
  const cnt=planned.length?nd+' of '+planned.length+' done'+(nx?' + '+nx+' extra':''):nx+' set'+(nx>1?'s':'')+', not in the plan';
  return '<section class="card" id="ex-'+esc(e.key)+'">'+__EXERCISE_HEADING__+exNotes(e)+
    '<div class="bara" id="bar-'+esc(e.key)+'">'+barArea(ex(e.key))+'</div>'+movementDefaults(e)+'<ul class="rows">'+e.rows.map(r=>rowHtml(e,r)).join('')+'</ul>'+(e.done?estimates(e):'')+'</section>';}
function estimates(e){const p=e.epley;let h='<div class="est">'+subHead('epley','ep-'+e.key,null);
  if(p&&p.floor!=null)h+='<p class="v">at least '+p.floor+' '+U()+' <small>(Epley, from '+g(p.weight)+' '+U()+' × '+p.reps+(p.runs?' a side':'')+')'+(p.waiting?'; '+p.waiting+' set'+(p.waiting>1?'s':'')+' waiting for your count left out':'')+'</small></p>';
  else h+='<p class="note">'+esc(p&&p.why||'Not known.')+'</p>';
  if(p&&p.machine&&p.words)h+='<p class="note">'+esc(p.words)+'</p>';
  return h+'</div>';}
// ---------------------------------------------------------------- the bar, its plates and the stick (one drawing per exercise)
const TH={55:5.5,45:5,35:4.5,25:3.8,15:3,10:2.6,5:2,2.5:1.6,1.25:1.2},DI={55:45,45:45,35:40,25:33,15:28,10:25,5:20,2.5:16,1.25:13};
const VW=360,VH=176,MID=180,CM=VW/220,BY=84,MAG=5;
const cx=c=>MID+c*CM;
// the stick is drawn MAG times life size, so its centre runs on a shorter track: at the end of its travel its drawn
// end touches the collar and never passes it (the stored place, in cm from the middle, is unchanged)
const HALF=4.8*MAG/2;const sx=c=>MID+c*(M.collar_cm-HALF)/M.edge_cm*CM;const cmOf=x=>(x-MID)/CM*M.edge_cm/(M.collar_cm-HALF);
function placeOf(e){const p=e.placement;return p&&p.on==='bar'&&p.usb?{cm:p.cm||0,usb:p.usb,set:true}:{cm:p&&p.cm||0,usb:p&&p.usb||'right',set:false};}
function stickSvg(x,y,usb,set){// the StickS3 seen from above (screen up), 48 x 24 mm drawn MAG times: screen at one end, the front button, then the USB end
  const L=4.8*MAG*CM,H=2.4*MAG*CM,x0=x-L/2,y0=y-H,dir=usb==='right'?1:-1,dev=css('--dev'),scr=css('--scr'),btn=css('--btn'),bg=css('--bg');
  const sx=dir>0?x0+L*0.07:x0+L*0.45,sw=L*0.48,bx=dir>0?x0+L*0.62:x0+L*0.30,ux=dir>0?x0+L-2.2:x0;
  let s='<g opacity="'+(set?1:0.55)+'"><rect x="'+x0+'" y="'+y0+'" width="'+L+'" height="'+H+'" rx="'+H*0.28+'" fill="'+dev+'" stroke="'+bg+'" stroke-width="1.5"'+(set?'':' stroke-dasharray="3 2"')+'/>';
  s+='<rect x="'+sx+'" y="'+(y0+H*0.18)+'" width="'+sw+'" height="'+H*0.64+'" rx="1.5" fill="'+scr+'"/>';
  s+='<rect x="'+bx+'" y="'+(y0+H*0.22)+'" width="'+L*0.08+'" height="'+H*0.56+'" rx="2" fill="'+btn+'"/>';
  s+='<rect x="'+ux+'" y="'+(y0+H*0.34)+'" width="2.2" height="'+H*0.32+'" fill="'+bg+'"/>';
__USB_LABEL__  return s;}
function stickG(c,pl){return stickSvg(sx(c),BY-2.5,pl.usb,pl.set)+'<rect x="'+(sx(c)-34)+'" y="'+(BY-40)+'" width="68" height="56" fill="transparent"/>';}
function COLLAR_X(sd){return cx(sd*(M.collar_cm+3));}
__PLATE_RECTS__function barSvg(e,ld,pl){const ink=css('--ink'),ink2=css('--ink2'),st=css('--steel'),st2=css('--steel2');
  let o='<rect x="'+cx(-M.collar_cm)+'" y="'+(BY-2.5)+'" width="'+(2*M.collar_cm*CM)+'" height="5" rx="2.5" fill="'+st+'"/>';
  [-1,1].forEach(sd=>{const c0=cx(sd*M.collar_cm),c1=COLLAR_X(sd),s1=cx(sd*110);
    o+='<rect x="'+Math.min(c0,c1)+'" y="'+(BY-13)+'" width="'+Math.abs(c1-c0)+'" height="26" rx="2" fill="'+st+'"/>';
    o+='<rect x="'+Math.min(c1,s1)+'" y="'+(BY-6)+'" width="'+Math.abs(s1-c1)+'" height="12" rx="3" fill="'+st2+'"/>';
    if(ld&&ld.side&&ld.side.length)o+=plateRects(ld.side,sd,ink);});
  for(let c=-42;c<=42;c+=2.4){if(Math.abs(c)<8||Math.abs(c)>21&&Math.abs(c)<25)continue;o+='<line x1="'+cx(c)+'" y1="'+(BY-2.5)+'" x2="'+cx(c+1.2)+'" y2="'+(BY+2.5)+'" stroke="'+ink2+'" stroke-width="0.7" opacity="0.5"/>';}
  o+='<line x1="'+MID+'" y1="'+(BY+8)+'" x2="'+MID+'" y2="'+(BY+16)+'" stroke="'+ink2+'"/><text x="'+MID+'" y="'+(BY+27)+'" text-anchor="middle" font-size="10" fill="'+ink2+'">middle</text>';
  o+=lr(ink2)+'<g class="stk">'+stickG(pl.cm,pl)+'</g>';
  return '<svg class="bar" data-svg="'+esc(e.key)+'" viewBox="0 0 '+VW+' '+VH+'" role="img" aria-label="The bar seen from where you stand, with the plates for the set marked below and the stick; drag the stick along it">'+o+'</svg>';}
function lr(ink2){return '<text x="4" y="'+(VH-8)+'" font-size="10.5" fill="'+ink2+'">← your left</text><text x="'+(VW-4)+'" y="'+(VH-8)+'" text-anchor="end" font-size="10.5" fill="'+ink2+'">your right →</text>';}
function bodySvg(e,ld){const ink=css('--ink'),ink2=css('--ink2');const ps=ld&&ld.plates||[];let o='';
  if(ps.length){const R=runs(ps),items=[];R.forEach(r=>{for(let i=0;i<r.n;i++)items.push(r.p);});
    const ws=items.map(p=>Math.max(12,(TH[p]||2)*CM*2.4));const tot=ws.reduce((a,b)=>a+b,0)+6*(items.length-1);let x=MID-tot/2;
    items.forEach((p,i)=>{const h=(DI[p]||20)*CM;o+='<rect x="'+x+'" y="'+(BY-h/2)+'" width="'+ws[i]+'" height="'+h+'" rx="2" fill="'+pcol(p)+'" stroke="'+pline()+'" stroke-width="0.6"/>';
      o+='<text x="'+(x+ws[i]/2)+'" y="'+(BY+45*CM/2+13)+'" text-anchor="middle" font-size="10.5" font-weight="600" fill="'+ink+'">'+g(p)+'</text>';x+=ws[i]+6;});}
  else o+='<text x="'+MID+'" y="'+(BY+4)+'" text-anchor="middle" font-size="13" fill="'+ink2+'">'+(ld&&ld.state==='body0'?'Body weight: nothing added':'No added weight drawn')+'</text>';
  o+='<text x="'+MID+'" y="16" text-anchor="middle" font-size="11" fill="'+ink2+'">Worn on you: only the weight you add is drawn</text>';
  return '<svg class="bar" viewBox="0 0 '+VW+' '+VH+'" role="img" aria-label="The plates added for the set marked below">'+o+'</svg>';}
const ONW={body:'Worn on you','weight stack':'On the weight stack',handle:'On the handle or attachment','moving part':'On a moving part of the machine'};
function posWords(e,pl){if(e.on!=='bar')return ONW[e.on]||'';if(!pl.set)return 'Not set: drag the stick to where it sits';const a=Math.abs(pl.cm),sd=pl.cm<0?'left':'right';
  return (a<0.5?'In the middle':Math.abs(a-M.edge_cm)<0.5?'At the '+sd+' collar':Math.round(a)+' cm '+sd+' of middle')+', USB to your '+pl.usb;}
// (2026-12-08, lift-exercise-facts) a machine: no plates, the weight is the setting the person logs
function machSvg(e,ld){const ink=css('--ink'),ink2=css('--ink2');
  let o='<text x="'+MID+'" y="16" text-anchor="middle" font-size="11" fill="'+ink2+'">'+esc(ONW[e.on])+': no plates are drawn</text>';
  o+='<text x="'+MID+'" y="'+(BY+6)+'" text-anchor="middle" font-size="18" font-weight="600" fill="'+ink+'">'+esc(ld&&ld.weight!=null?g(ld.weight)+' '+U():'No weight given')+'</text>';
  o+='<text x="'+MID+'" y="'+(BY+28)+'" text-anchor="middle" font-size="11" fill="'+ink2+'">the setting you log for this machine</text>';
  return '<svg class="bar" viewBox="0 0 '+VW+' '+VH+'" role="img" aria-label="The machine setting for the set marked below">'+o+'</svg>';}
const ONS=[['bar','Barbell'],['body','On my body'],['weight stack','On a weight stack'],['handle','Handle or attachment'],['moving part','Other moving part']];
function moves(on){return on==='handle'||on==='moving part';}
function isMachine(on){return moves(on)||on==='weight stack';}
function setupLine(f){
  if(f.uncertain)return 'Setup unknown at recording time';
  return [FL.on[f.stick_on],f.machine,moves(f.stick_on)&&FL.conc[f.concentric_is],FL.starts[f.starts_with],
    f.concentric_is==='down'&&'Speed measures the return'].filter(Boolean).join(' · ');
}
function movementCue(e){
  if(!e.placement||!e.starts||moves(e.on)&&!e.concentric_stated)return '';
  const lift=e.starts==='concentric',up=lift===(e.concentric!=='down');
  if(e.on==='weight stack')return lift?'The stack rises first.':'The stack lowers first.';
  if(moves(e.on))return 'The weight '+(lift?'rises':'lowers')+' first. The stick moves '+(up?'up.':'down.');
  return (lift?'Lift':'Lower')+' the weight first. The stick moves '+(up?'up.':'down.');
}
// A planned row carries the current default even when its recording used an older one.
function movementDefaults(e){
  const seen=new Set();
  let h='';
  for(const r of e.rows){
    const v=r.variation||'';
    if(!('movement' in r)||seen.has(v)||r.kind==='extra'&&!r.done?.exercise)continue;
    seen.add(v);
    h+='<button class="fxl" data-movement="'+esc(e.key)+'" data-variation="'+esc(v)+'" aria-expanded="false">'+
      '<span class="t"><b>Future sets · '+esc(v||'No variation')+'</b><br>'+
      esc(r.movement?.description||'Movement (optional)')+'</span><span class="c">'+(r.movement?'Edit':'Add')+'</span></button>';
  }
  return h;
}
// Keep the draft, including a failed save, across day refreshes and row reordering.
// Key by the exact write target, never the row index or the currently selected set.
const movementEditors=new Map();
function bindMovement(b){
  const row=b.closest('.row'),e=ex(row?row.dataset.ex:b.dataset.movement);
  const s=row&&findSet(row.dataset.rec),v=b.dataset.variation;
  const target=s?{exercise:e.name,recording:s.rec}:{exercise:e.name,variation:v};
  const key=JSON.stringify([M.day,target]);
  function attach(form){
    (row?b.closest('.dl'):b).after(form);
    b.setAttribute('aria-expanded','true');
    form.opener=b;
  }
  if(movementEditors.has(key))attach(movementEditors.get(key));
  b.onclick=()=>{
    const open=movementEditors.get(key);
    if(open){open.querySelector('[data-skip]').click();return;}
    const record=s?s.movement:e.rows.find(r=>(r.variation||'')===v).movement;
    const scope=s?'This set only · '+(s.time||e.name):'Future sets · '+(v||'No variation');
    const form=movementForm(scope,record,!!e.sides,!!s);
    movementEditors.set(key,form);
    attach(form);
    const fields=form.querySelector('fieldset'),submit=form.querySelector('[type=submit]');
    function close(){
      movementEditors.delete(key);
      form.remove();
      form.opener.setAttribute('aria-expanded','false');
      form.opener.focus();
    }
    form.querySelector('[data-skip]').onclick=close;
    form.onsubmit=async ev=>{
      ev.preventDefault();
      if(fields.disabled)return;
      const movement=movementValue(form);
      if(!movement&&!record)return;
      fields.disabled=true;
      submit.textContent='Saving…';
      const ok=await post('/today/movement',{...target,movement});
      if(ok)close();
      else{
        fields.disabled=false;
        submit.textContent=movement?'Confirm':'Confirm removal';
        submit.focus({preventScroll:true});
      }
    };
    form.focus({preventScroll:true});
    form.scrollIntoView({block:'nearest'});
  };
}
function movementValue(form){
  const {detail,...answers}=Object.fromEntries(new FormData(form));
  if(detail.trim())answers.detail=detail.trim();
  else if(Object.values(answers).every(value=>value==='unknown'))return null;
  return {...answers,source:'confirmed'};
}
function movementForm(scope,record,switches,oneSet){
  const m=record?.movement||{};
  const choice=(name,label,options)=>'<label>'+label+'<select name="'+name+'">'+
    Object.entries({unknown:'Unsure',...options}).map(([value,text])=>
      '<option value="'+value+'"'+(value===m[name]?' selected':'')+'>'+text+'</option>').join('')+'</select></label>';
  const sides=choice('sides','How do you use each side?',{together:'Both together',blocks:'One side, then the other',alternating:'Alternate each rep',one_side:'One side only'});
  const form=document.createElement('form');
  form.className='askrow fixrow movement';
  form.tabIndex=-1;
  form.setAttribute('aria-label','Movement · '+scope);
  form.innerHTML='<fieldset><legend>'+esc(scope)+'</legend>'+
    (oneSet?'<p class="setup-note">'+esc(record?.description||'No movement saved for this set.')+'</p>':'')+
    '<p class="setup-note">'+(oneSet?'Future sets stay the same.':'You can record even if you’re unsure.')+'</p>'+
    choice('origin','Where does the weight start?',{floor:'On the floor',rack:'On a rack',in_position:'Already in position',other:'Somewhere else'})+
    choice('before','Do you pick it up just to get ready?',{none:'No pickup',once:'Once before the set',each_rep:'Before every rep'})+
    choice('first','How does the rep itself begin?',{raise:'Raise the weight',lower:'Lower the weight'})+
    choice('after','After the last rep?',{put_away:'Put the weight away',rerack:'Return it to the rack',none:'No extra movement'})+
    (switches||m.sides&&m.sides!=='unknown'?sides:'<details><summary>Side order (optional)</summary>'+sides+'</details>')+
    '<label>In your words (optional, 160 characters)<input name="detail" maxlength="160" value="'+esc(m.detail)+'"></label>'+
    '<div class="ctl">'+(record?'<button type="button" class="btn clear">Clear</button>':'')+
    '<button type="button" class="btn" data-skip>Skip</button><button type="submit" class="btn pri" aria-live="polite">Confirm</button></div></fieldset>';
  const submit=form.querySelector('[type=submit]');
  function update(){
    const empty=!movementValue(form);
    submit.disabled=empty&&!record;
    submit.textContent=empty&&record?'Confirm removal':'Confirm';
  }
  if(record)form.querySelector('.clear').onclick=()=>{
    for(const el of form.querySelectorAll('select'))el.value='unknown';
    form.elements.detail.value='';
    update();
  };
  form.oninput=update;
  update();
  return form;
}
function fixRow(s){
  const f=ui.fix[s.rec];
  const choice=(name,label,opts)=>'<label>'+label+'<select name="'+name+'">'+opts.map(([k,t])=>
    '<option value="'+esc(k)+'"'+((f[name]||'')===k?' selected':'')+'>'+esc(t)+'</option>').join('')+'</select></label>';
  return '<li class="askrow fixrow"><form data-correct="'+esc(s.rec)+'"><b>Correct this set only</b>'+
    '<p class="setup-note">'+esc(s.exercise)+' · '+esc(s.time)+' · Upcoming sets stay the same.</p>'+
    choice('stick_on','Where was the stick?', [['','Choose a location'],...ONS])+
    '<label class="station">Machine name (optional)<input name="machine" maxlength="48" value="'+esc(f.machine)+'" placeholder="e.g. Cable 2"></label>'+
    choice('starts_with','What did the weight do first?', [['','Unknown'],['concentric','Lift'],['eccentric','Lower']])+
    choice('concentric_is','Which way did the stick move as you pushed or pulled against the weight?', [['','Neither or unsure'],['up','Up'],['down','Down']])+
    '<p class="setup-note" data-direction-help>The weight and the stick can move in different directions.</p>'+
    '<div class="ctl"><button type="button" class="btn sm" data-cancel>Cancel</button>'+
    '<button class="btn sm pri" type="submit">Save this set</button></div></form></li>';
}
function bindCorrection(form){
  const rec=form.dataset.correct,f=ui.fix[rec],el=form.elements;
  function show(){
    el.machine.parentElement.hidden=!isMachine(f.stick_on);
    el.concentric_is.parentElement.hidden=form.querySelector('[data-direction-help]').hidden=!moves(f.stick_on);
    form.querySelector('[type=submit]').disabled=!f.stick_on||!!f.busy;
  }
  form.oninput=ev=>{
    const {name,value}=ev.target;
    if(name==='stick_on'&&value!==f.stick_on){f.concentric_is=el.concentric_is.value='';
      if(!isMachine(value))f.machine=el.machine.value='';}
    f[name]=value;show();
  };
  form.querySelector('[data-cancel]').onclick=()=>{delete ui.fix[rec];render();};
  form.onsubmit=async ev=>{
    ev.preventDefault();if(!f.stick_on||f.busy)return;
    const setup={stick_on:f.stick_on,starts_with:f.starts_with||''};
    if(moves(f.stick_on))setup.concentric_is=f.concentric_is||'';
    if(isMachine(f.stick_on))setup.machine=(f.machine||'').trim();
    f.busy=true;show();
    const ok=await post('/today/set-setup',{recording:rec,exercise:f.exercise,setup});
    f.busy=false;if(ok)delete ui.fix[rec];render();
  };show();
}
// Only a stated direction and starting phase can animate a rep. The first half
// describes the exercise, while the direction during effort belongs to the mount.
const mountIcons={
  'machine':'<svg aria-hidden="true" viewBox="0 0 42 28" fill="none" stroke="currentColor" stroke-linecap="round" stroke-width="2.4"><path d="M6 25V7q0-4 4-4h23v10M3 25h16M12 4v9M5 16l4-3h6l4 3"/><path d="M27 15h12m-12 5h12m-12 5h12" stroke-width="3.5"/></svg>',
  'bar':'<svg aria-hidden="true" viewBox="0 0 42 28" fill="none" stroke="currentColor" stroke-linecap="round" stroke-width="3"><path d="M2 14h38M5 9v10M37 9v10M10 5v18M32 5v18"/></svg>',
  'body':'<svg aria-hidden="true" viewBox="0 0 42 28" fill="none" stroke="currentColor" stroke-linecap="round" stroke-width="2.3"><circle cx="21" cy="6" r="4.5"/><path d="M10 25v-5q0-6 6-6h10q6 0 6 6v5M16 21v4m10-4v4"/></svg>',
  'handle':'<svg aria-hidden="true" viewBox="0 0 42 24"><path d="M21 2v6m-8 5 8-5 8 5M3 19l9-6h18l9 6"/><path d="M3 19l7-5m22 0 7 5" stroke-width="5"/><rect class="device" x="15" y="11" width="12" height="6" rx="1.5"/></svg>',
  'weight stack':'<svg aria-hidden="true" viewBox="0 0 42 24"><path d="M21 1v9M7 11h28M7 16h28M7 21h28" stroke-width="3.4"/><rect class="device" x="23.5" y="2" width="12" height="6" rx="1.5"/></svg>',
  'moving part':'<svg aria-hidden="true" viewBox="0 0 42 24"><path d="M10 2v20m22-20v20"/><rect x="5" y="6" width="32" height="12" rx="3"/><rect class="device" x="15" y="9" width="12" height="6" rx="1.5"/></svg>',
};
const tracker='<rect x="-21" y="-11" width="42" height="22" rx="4" fill="var(--acc)" stroke="var(--bg)" stroke-width="1.7"/><rect x="-17" y="-8" width="23" height="16" rx="2.5" fill="#102136"/><path d="M-10 -4v2m9-2v2m-9 4q4 4 9 0M13 -4v8" stroke="white" stroke-width="2" stroke-linecap="round" fill="none"/><rect x="19" y="-4" width="3" height="8" rx="1" fill="#142231"/>';
function motionPicture(e,paused){
  const m=e.on,dir=moves(m)?(e.concentric_stated?e.concentric:null):'up';
  const movesFirst=!!(dir&&e.starts),up=(dir==='up')===(e.starts==='concentric');
  const lines='stroke="currentColor" stroke-width="4" fill="none" stroke-linejoin="round" stroke-linecap="round"';
  let bg='',obj='',x=170,y=72;
  if(m==='weight stack'){
    bg='<path d="M102 9v124m126-124v124M82 134h166" '+lines+' opacity=".5"/><rect x="88" y="115" width="154" height="17" rx="4" fill="currentColor" opacity=".45"/>';
    obj='<path d="M165 -30V51" '+lines+'/>'+[51,67,83].map(y=>'<rect x="88" y="'+y+'" width="154" height="14" rx="3" fill="currentColor"/><circle r="3" cx="165" cy="'+(y+7)+'" fill="var(--page)"/>').join('');
    x=196;y=40;
  }else if(m==='handle'){
    const cable=dir==='down'?'M165 -32V55':dir==='up'?'M165 180V89':'M-10 72H130';
    obj='<path d="'+cable+'" '+lines+'/><path d="M130 72l35 -17 35 17-35 17z" '+lines+'/><path d="M64 87l28-15h146l28 15" stroke="currentColor" stroke-width="9" stroke-linejoin="round" stroke-linecap="round" fill="none"/><path d="M60 89l35-18m140 0 35 18" stroke="var(--ink)" stroke-width="16" stroke-linecap="round"/>';
    x=165;
  }else if(m==='body'){
    obj='<circle cx="167" cy="40" r="17" fill="currentColor"/><path d="M120 111V87Q120 64 145 64H189Q214 64 214 87V111M142 110V90M192 110V90" '+lines+'/><path d="M124 83H210" stroke="currentColor" stroke-width="10"/>';
    x=167;y=83;
  }else{
    bg='<path d="M109 9V135M221 9V135" '+lines+' opacity=".5"/>';
    obj='<rect x="92" y="46" width="146" height="52" rx="9" fill="currentColor"/><path d="M117 58v28m10-28v28m76-28v28m10-28v28" stroke="var(--bg)" stroke-width="4" opacity=".6"/>';x=165;
  }
  const dy=m==='weight stack'?16:m==='body'?18:25,shift=movesFirst?(up?dy:-dy):0;
  const arrow=movesFirst?'<g class="cue"><path d="M0 23V-23M-9 -14L0 -23L9 -14" transform="translate(302 72) rotate('+(up?0:180)+')" fill="none" stroke="var(--acc)" stroke-width="4" stroke-linejoin="round" stroke-linecap="round"/></g>':'';
  const subject={'weight stack':'Weights move',handle:'Handle moves','moving part':'Stick moves',body:'You move'}[m];
  const caption=movesFirst?subject+(up?' up':' down'):'';
  const label=m==='weight stack'?'Stick lying flat on top of the plates':ONW[m];
  const rep=movesFirst?' data-rep="'+esc(JSON.stringify([M.day,e.key,m,e.starts,dir]))+'"':'';
  return '<div class="motion'+(paused?' paused':'')+'"'+rep+'><svg viewBox="0 0 360 144" role="img" aria-label="'+esc(label)+'">'+
    bg+'<g class="ride" style="--start:'+shift+'px;--end:'+(-shift)+'px">'+obj+
    '<g class="sensor" transform="translate('+x+' '+y+')">'+tracker+'</g></g>'+arrow+'</svg>'+
    (caption?'<button class="pause" data-pause="'+esc(e.key)+'" aria-label="'+(paused?'Play':'Pause')+' animation">'+(paused?'▶':'Ⅱ')+'</button><p aria-live="polite">'+caption+'</p>':'')+'</div>';
}
function factBtns(attr,k,cur,opts,icons=false){
  return opts.map(([value,label])=>'<button data-'+attr+'="'+esc(value)+'" data-ex="'+esc(k)+'" class="'+
    (cur===value?'on':'')+'" aria-pressed="'+(cur===value)+'">'+(icons?mountIcons[value]:'')+esc(label)+'</button>').join('');
}
function barArea(e){
  const id=shownId(e),r=e.rows.find(x=>slotId(e,x)===id),pl=placeOf(e);
  // Never draw the previous placement's plates while waiting for the recalculated load.
  const ld=r&&M.loads[r.load],drawing=e.loadingChanged&&ld?{weight:ld.weight}:ld;
  const bar=e.on==='bar',k=esc(e.key);
  const graphic='<div class="bw">'+(bar?barSvg(e,drawing,pl):e.on==='body'?bodySvg(e,drawing):machSvg(e,drawing))+
    (bar?'<button class="flip" data-flip="'+k+'" style="left:'+(sx(pl.cm)/VW*100).toFixed(2)+'%" aria-label="Drag to move the stick along the bar; tap to flip it end for end">↔ Drag · tap to flip</button>':'')+'</div>';
  const words=ld&&!e.loadingChanged?ld.words:'';
  const cap=r?'<b>'+esc(rowName(r))+'</b>'+(words?' · '+esc(words):''):'';
  const load='<p class="cap" title="'+esc(words)+'">'+(e.saving?'<span role="status">Saving…</span> ':'')+cap+'</p>';
  if(ui.fx[e.key]===undefined&&e.ask_facts)ui.fx[e.key]={ask:true};
  const st=ui.fx[e.key];
  if(!st)return graphic+load+'<button class="fxl" data-fxopen="'+k+'" aria-expanded="false" aria-label="'+esc(e.facts_line+'. '+FL.change)+'"><span class="t">'+esc(e.facts_line)+'</span><span class="c">'+esc(FL.change)+'</span></button>';
  return load+factsArea(e,st,pl,graphic);
}
function factsArea(e,st,pl,graphic){
  const k=esc(e.key),on=e.placement?e.on:'',machine=st.picking||isMachine(on);
  const kind=machine?'machine':on;
  let h='<div class="fxo" id="fx-'+k+'">'+(st.ask?'<p class="fxh">'+esc(FL.ask_title)+'</p><p class="fxs">'+esc(FL.ask_sub)+'</p>':'<p class="setup-note">For upcoming sets</p>')+
    '<div class="posl"><p class="q">Where’s the stick?</p>'+ibtn('bar-'+e.key,W.bar.title)+'</div>'+ipanel('bar','bar-'+e.key)+
    '<div class="choices" role="group" aria-label="Stick placement">'+
    factBtns('on',k,kind,[['machine','Machine'],['bar','Barbell'],['body','On me']],true)+'</div>';
  if(machine)h+='<p class="q">Which part of the machine?</p><div class="choices parts" role="group" aria-label="Machine part">'+
    factBtns('on',k,on,[['handle','Handle'],['weight stack','Weight stack'],['moving part','Other part']],true)+'</div>';
  if(st.picking)return h+'<button class="adjust" data-cancelpart="'+k+'">Cancel</button></div>';
  if(on==='bar'){
    const pos=pl.set?(pl.cm===0?'middle':Math.abs(pl.cm)===M.edge_cm?(pl.cm<0?'left':'right'):''):'';
    h+=graphic+'<p class="pos'+(!pl.set?' unset':'')+'" data-pos="'+k+'">'+esc(posWords(e,pl))+'</p>'+
      '<div class="choices" role="group" aria-label="Position on the bar">'+factBtns('barpos',k,pos,[['left','Left'],['middle','Middle'],['right','Right']])+'</div>';
  }else if(on){
    h+=motionPicture(e,st.paused);
    if(on==='handle')h+='<p class="setup-note">A bar on a cable counts as a handle.</p>';
    if(on==='moving part')h+='<p class="setup-note">For a moving seat, lever or sled.</p>';
  }
  const quick=machine&&e.starts&&(!moves(on)||e.concentric_stated)&&!st.edit;
  const actions=on==='bar'?['Lift the bar','Lower the bar']:on==='body'?['Move up','Move down']:['Push or pull','Ease back'];
  h+='<div class="top"><p class="q">How does the rep begin?</p>'+
    (quick?'<button class="adjust" data-motion="'+k+'">Change</button>':'')+'</div>';
  if(quick)h+='<p class="setup-note">'+actions[e.starts==='concentric'?0:1]+'</p>';
  else{
    h+='<div class="choices two" role="group" aria-label="How does the rep begin?">'+
      factBtns('starts',k,e.starts||'',[['concentric',actions[0]],['eccentric',actions[1]]])+'</div>';
    if(moves(on))h+='<p class="q">When you push or pull, the stick goes…</p><div class="choices" role="group" aria-label="Stick direction when pushing or pulling">'+
      factBtns('conc',k,e.concentric_stated?e.concentric:'',[['up','↑ Up'],['down','↓ Down'],['','Sideways or unsure']])+'</div>';
  }
  if(moves(on)&&e.concentric_stated&&e.concentric==='down')h+='<p class="setup-note">Speed measures the return trip up.</p>';
  h+='<details class="more" data-more="'+k+'"'+(st.more?' open':'')+'><summary>More options'+(e.sides?' · Switching sides':'')+'</summary>'+
    '<div class="sides"><b>Switch sides during the set</b><button class="btn sm'+(e.sides?' on':'')+'" data-sides="'+k+'" role="switch" aria-label="Switch sides during the set" aria-checked="'+!!e.sides+'">'+(e.sides?'On':'Off')+'</button></div>'+
    '<p class="setup-note">One arm or leg, then the other. Count reps per side.</p>';
  if(machine)h+='<label class="machine">Machine name (optional)<input data-machine="'+k+'" maxlength="48" value="'+esc(ui.machines[e.key]??e.placement?.machine)+'" placeholder="e.g. Cable 2"></label>'+
    '<p class="setup-note">Use the same name to compare speeds across visits.</p>';
  return h+'</details><div class="fxd"><button class="btn pri" data-fxdone="'+k+'">'+(st.ask?'Use this setup':esc(FL.done))+'</button></div></div>';
}
function settingsFold(){const s=M.settings,open=ui.folds.bp;
  return '<details class="fold" data-fold="bp" id="bp"'+(open?' open':'')+'><summary><span>Bar and plates <small>'+g(s.bar_lb)+' '+U()+' bar · '+s.plates.map(g).join(', ')+'</small></span></summary><div>'+
   '<p>Used to work out the plates of every set on this page.</p>'+
   '<div class="ctl"><span class="sn">The bar</span><span class="step"><button data-bar="-5" aria-label="5 '+U()+' lighter">−</button><output>'+g(s.bar_lb)+'</output><button data-bar="5" aria-label="5 '+U()+' heavier">+</button></span><span class="sn">'+U()+'</span></div>'+
   '<p class="fine">The plates your gym has (any number of each); tap to add or remove:</p><div class="plates">'+s.known_plates.map(p=>'<button data-plate="'+p+'" aria-pressed="'+(s.plates.includes(p)?'true':'false')+'" class="'+(s.plates.includes(p)?'on':'')+'"><i style="background:'+pcol(p)+'"></i>'+g(p)+'</button>').join('')+'</div></div></details>';}
// ---------------------------------------------------------------- the page
function figTitle(){return M.is_today?W.figures.title:M.future?M.weekday+'’s plan in numbers':M.weekday+'’s stats';}
function figures(){const f=M.figures,p=f.planned,none=!f.sets;let t='';
  if(none&&p.sets){t+='<div class="tile plan"><div class="k">Sets</div><div class="v">'+p.sets+'</div><div class="x">planned</div></div>';
    t+='<div class="tile plan"><div class="k">Reps</div><div class="v">'+p.reps+'</div><div class="x">planned'+(p.reps_unknown?' (+'+p.reps_unknown+' sets with no reps given)':'')+'</div></div>';
    t+='<div class="tile plan"><div class="k">Tonnage</div><div class="v">'+Math.round(p.tonnage).toLocaleString('en-US')+'<small> '+U()+'</small></div><div class="x">planned</div></div>';
    if(p.body_added)t+='<div class="tile plan w3"><div class="x">Plus '+Math.round(p.body_added).toLocaleString('en-US')+' '+U()+' added on the body (counted apart: only the added weight is known)</div></div>';}
  else if(none){return '<p class="empty">No sets recorded'+(M.is_today?' yet today':'')+', and nothing planned.</p>';}
  else{const mins=f.first&&f.last?Math.round((+f.last.slice(0,2)*60+ +f.last.slice(3))-(+f.first.slice(0,2)*60+ +f.first.slice(3))):null;
    t+='<div class="tile"><div class="k">Sets</div><div class="v">'+f.sets+'</div><div class="x">'+(p.sets?'of '+p.sets+' planned':'&nbsp;')+'</div></div>';
    t+='<div class="tile"><div class="k">Reps</div><div class="v">'+f.reps+'</div><div class="x">'+(p.reps?'of '+p.reps+' planned':'&nbsp;')+'</div></div>';
    t+='<div class="tile"><div class="k">Time</div><div class="v" style="font-size:17px">'+esc(f.first||'')+(f.last&&f.last!==f.first?'–'+esc(f.last):'')+'</div><div class="x">'+(mins?mins+' min':'&nbsp;')+'</div></div>';
    t+='<div class="tile w2"><div class="k">Tonnage</div><div class="v">'+Math.round(f.tonnage).toLocaleString('en-US')+'<small> '+U()+'</small></div><div class="x">'+(p.tonnage?'planned '+Math.round(p.tonnage).toLocaleString('en-US')+' '+U():'every counted rep × the weight')+'</div></div>';
    t+='<div class="tile"><div class="k">Past the mark</div><div class="v">'+f.past+'<small> of '+f.with_mark+'</small></div><div class="x">sets with a mark</div></div>';
    let sp='';f.per_ex.forEach(e=>{sp+='<li><span>'+esc(e.name)+'</span><span>'+Math.round(e.lb).toLocaleString('en-US')+' '+U()+' · '+e.reps+' reps</span></li>';});
    f.body.forEach(e=>{sp+='<li class="apart"><span>'+esc(e.name)+' (on the body: added weight only, not in the total)</span><span>'+Math.round(e.lb).toLocaleString('en-US')+' '+U()+' · '+e.reps+' reps</span></li>';});
    if(f.no_weight)sp+='<li class="apart"><span>'+f.no_weight+' set'+(f.no_weight>1?'s':'')+' with no weight, not counted</span><span></span></li>';
    t='<div class="tiles">'+t+'</div>'+(sp?'<ul class="split" aria-label="Tonnage by exercise">'+sp+'</ul>':'');return t;}
  return '<div class="tiles">'+t+'</div>';}
function nextCard(){const n=M.next_set;if(!M.is_today||!M.planned_any)return '';
  if(!n)return '<section class="card" id="next">'+head('next','next','Plan done','')+'<p class="empty">Every set of today’s plan has a recording. Well done.</p></section>';
  const e=M.exercises.find(x=>x.key===n.key),r=e.rows.find(r=>isNext(e,r));const lbl=n.warm?'Warm-up'+(n.sets>1?', set '+n.set_no+' of '+n.sets:''):'Set '+n.set_no+' of '+n.sets;
  const v=r?variationText(r):'',cue=isMachine(e.on)?movementCue(e):'';
  return '<section class="card nx" id="next">'+head('next','next',null)+'<button class="go" data-go="'+esc(e.key)+'" data-slot="'+esc(r?slotId(e,r):'')+'" aria-label="'+esc(n.exercise+(v?', '+v:'')+(cue?', '+cue:'')+', '+planText(n.weight,n.reps,e.on==='body')+', '+lbl+': go to the exercise')+'"><span class="big">'+esc(n.exercise)+'</span>'+(v?'<span class="variation">'+esc(v)+'</span>':'')+
    (cue?'<span class="setup-note">'+esc(cue)+'</span>':'')+'<span class="r2"><span class="t"><span class="what">'+esc(planText(n.weight,n.reps,e.on==='body'))+'</span><span class="what">'+esc(lbl)+'</span>'+
    (noteText(n.note)?'<span class="note">'+esc(noteText(n.note))+'</span>':'')+'</span>'+plateMini(M.loads[n.load],1.5)+'</span></button></section>';}
// keep the reader's place: the row (or card) at the top of the screen stays where it is when the page is drawn again
function anchorNow(){if(window.scrollY<1)return null;const y=innerHeight*0.45;let best=null,bd=1e9;
  for(const sel of ['.row[id],.askrow[id]','section.card[id],details.fold[id]']){for(const el of document.querySelectorAll(sel)){const r=el.getBoundingClientRect();
      const d=r.top<=y&&r.bottom>=y?0:Math.min(Math.abs(r.top-y),Math.abs(r.bottom-y));if(d<bd&&r.bottom>0&&r.top<innerHeight){bd=d;best={id:el.id,top:r.top};}}
    if(best)return best;}return null;}
// Saving a tap draws the card immediately and replaces the day again on acknowledgement.
// Resume the same rep (including a paused one) on both redraw paths, before the next paint.
function replaceWorkout(root,html){
  const times=new Map();
  for(const box of root.querySelectorAll('[data-rep]')){
    const time=box.querySelector('.ride').getAnimations?.()[0]?.currentTime;
    if(time!=null)times.set(box.dataset.rep,time);
  }
  root.innerHTML=html;
  if(!times.size)return;
  for(const box of root.querySelectorAll('[data-rep]')){
    const time=times.get(box.dataset.rep);
    if(time==null)continue;
    for(const part of box.querySelectorAll('.ride,.cue')){
      for(const animation of part.getAnimations())animation.currentTime=time;
    }
  }
}
function render(){if(dragging)return;
  const keep=window.scrollY,an=anchorNow();__DAY_HEADER__  h+=M.exercises.map(exerciseCard).join('');
  h+=deletedFold();
  if(M.exercises.length)h+=settingsFold();
  h+='<details class="fold" data-fold="about" id="about"'+(ui.folds.about?' open':'')+'><summary>About this page</summary><div>'+ABOUT.map(p=>'<p>'+esc(p)+'</p>').join('')+'<p>'+esc(M.plan.words)+'</p></div></details>';
  h+=profileFold();
  h+=coachFold();
  const active=document.activeElement?.closest('.movement')&&document.activeElement;
  replaceWorkout($('app'),h);
  bind();if($('setup'))window.dispatchEvent(new Event('today-rendered'));
  if(active?.isConnected)active.focus({preventScroll:true});
  // The dashboard adds "Last time" links above the exercise during today-rendered.
  // Measure the final layout before restoring the reader's position.
  const n=an&&$(an.id);
  const delta=n?n.getBoundingClientRect().top-an.top:keep-window.scrollY;
  if(Math.abs(delta)>=1)window.scrollBy(0,delta);
}
// ---------------------------------------------------------------- (2026-12-11, program-rules) a day with no plan
// One plain line where the plan would be; under it, folded and read-only, what the program holds for the weekday (each
// row: exercise, sets x reps, the weight it stands at, its rule). Never drawn as the plan: no rows to fill, no plates.
function planWarning(){
  const p=M.plan;
  if(p.issue_count){
    const more=p.issue_count-p.issues.length;
    return '<section class="card plan-warning" role="alert" id="plan-warning"><h2>Plan can’t sync to the stick</h2>'+
      '<p>Fix '+p.issue_count+(p.issue_count===1?' problem':' problems')+' in the Plan tab. The stick keeps its previous plan.</p>'+
      '<ul>'+p.issues.map(x=>'<li>'+esc(x)+'</li>').join('')+(more?'<li>'+more+' more</li>':'')+'</ul>'+
      '<p>Keep each day to 64 rows, including warm-ups. Then hold Front in Lift to refresh.</p></section>';
  }
  if(p.row_count>16)return '<section class="card plan-warning" role="status" id="plan-capacity">'+
    'This plan has '+p.row_count+' rows. Older sticks can load only 16 and will keep their previous plan. Check for 64-row support before lifting.</section>';
  if(M.is_today && p.row_count && p.source==='sheet')
    return '<section class="card plan-warning" role="status" id="plan-capacity" hidden></section>';
  return '';
}
function noPlan(){const w=W.noplan;
  let h='<section class="card" id="noplan"><p class="np"><b>'+esc(w.title)+'</b></p><p class="cs">'+esc(w.sub)+' '+esc(M.figures.sets?w.sets:w.none)+'</p>';
  const rows=M.program_day||[];
  if(rows.length){const open=ui.folds.prog;
    h+='<details class="fold" data-fold="prog" id="progday"'+(open?' open':'')+'><summary><span>'+esc(w.prog.replace('{weekday}',M.weekday))+'</span></summary><div><p>'+esc(w.prog_sub)+'</p><ul class="dlist prog">';
    rows.forEach(r=>{const sr=r.sets+(r.reps?' × '+r.reps:' sets');
      h+='<li><span class="t">'+esc(r.exercise)+(r.variation?' · '+esc(r.variation):'')+'<small>'+esc(sr)+' · '+esc(wText(r.weight,false))+'</small>'+(r.progression?'<small class="rule">'+esc(w.rule)+': '+esc(r.progression)+'</small>':'')+'</span></li>';});
    h+='</ul></div></details>';}
  return h+'</section>';}
// ---------------------------------------------------------------- (2026-12-10, profile-sections) the Profile tab, read-only
function profileFold(){const p=M.profile;if(!p||p.state==='none')return '';const w=p.words||{},open=ui.folds.profile;
  const secs=p.sections||[],n=secs.filter(x=>x.text).length;
  const sm=p.state==='ok'?(n+' of '+secs.length+' written'):p.state==='reading'?'reading the sheet':'not read';
  let h='<details class="fold" data-fold="profile" id="profile"'+(open?' open':'')+'><summary><span>'+esc(w.title||'About you')+' <small>'+esc(sm)+'</small></span></summary><div>';
  if(p.state==='reading')h+='<p>Reading the sheet…</p>';
  else if(p.state==='error')h+='<p>The sheet could not be read just now ('+esc(p.why||'no answer')+'). It is read again when this page is next opened; your coach reads it directly.</p>';
  else{if(p.old)h+='<p>The sheet\'s Profile tab still has its old single column: all of it is shown as About me.</p>';
    h+='<ul class="prof">'+secs.map(x=>'<li><b>'+esc(x.name)+'</b><small>'+(x.text?(x.changed?'changed '+esc(x.changed):'date not known'):'Nothing written yet')+'</small>'+
      (x.text?'<p class="ptx">'+esc(x.text)+'</p>':'<p class="pex">'+esc(x.empty||'')+'</p>')+'</li>').join('')+'</ul>';
    if(p.earlier)h+='<p class="fine">'+p.earlier+' earlier version'+(p.earlier>1?'s are':' is')+' kept in the sheet.</p>';}
  h+='<p class="fine">'+esc(w.how||'')+'</p>';
  return h+'</div></details>';}
// ---------------------------------------------------------------- (2026-12-09, coach-signin) Coach apps
// the code lives in this page only (never in the day's JSON); a new one replaces the old one
function hm(t){return new Date(t*1000).toLocaleTimeString('en-US',{hour:'numeric',minute:'2-digit'});}
function coachFold(){const c=M.coach;if(!c)return '';const n=(c.connections||[]).length,open=ui.folds.coach;
  let h='<details class="fold" data-fold="coach" id="coach"'+(open?' open':'')+'><summary><span>Coach apps <small>'+(n?n+' connected':'none connected')+'</small></span></summary><div>';
  if(!c.on){h+='<p>Connecting a coach app is not set up on this server yet.</p>';}
  else{const k=ui.code&&ui.code.until>Date.now()/1000?ui.code:null;
    h+='<p>Connect an AI coach app (Claude, for example) to your workout log. In the app, add a custom connector with this address:</p>'+
      '<div class="say" id="say">Add a custom connector at '+esc(c.address)+'</div><button class="btn sm" data-copy="say">Copy</button>'+
      '<h3>Connect a coach</h3><p>Start the connection in your coach app, then tap Allow when it shows up at the top of this page.</p>'+
      '<details class="sub" data-fold="ccode" id="ccode"'+(ui.folds.ccode?' open':'')+'><summary>Use a code instead</summary><div>';
    if(k)h+='<p>When the app\'s sign-in page asks for a code:</p><p class="cc" id="cc">'+esc(k.shown)+'</p><div class="ccb"><button class="btn" data-copy="cc">Copy code</button></div>'+
      '<p class="fine">Works until '+esc(hm(k.until))+', once. Paste it on the app\'s sign-in page (Type a code instead).</p>';
    else h+='<p>Only if the app\'s sign-in does not show up here: make a one-time code and type it on the app\'s sign-in page. It works for 10 minutes.</p><button class="btn" data-mkcode="1">Make a code</button>';
    h+='</div></details><h3>Connected</h3>';
    if(!n)h+='<p>No coach app is connected.</p>';
    else h+='<ul class="conns">'+c.connections.map(x=>{const q=ui.endc[x.id];return '<li><b>'+esc(x.app)+'</b><small>Goes back to '+esc(x.host)+' · connected '+esc(x.made)+' · '+(x.last_used?'last used '+esc(x.last_used):'not used yet')+'</small>'+
      (q?'<div class="ctl"><button class="btn sm" data-cendyes="'+esc(x.id)+'">End this connection</button><button class="btn sm" data-cendno="'+esc(x.id)+'">Keep it</button></div>':'<button class="btn sm" data-cend="'+esc(x.id)+'">End…</button>')+'</li>';}).join('')+'</ul>';}
  h+='<p class="fine">'+(c.secret_path_on?'The older private connector address still works too.':'The older private connector address is switched off.')+'</p>';
  return h+'</div></details>';}
// (2026-12-11, connect-simpler) a coach app's sign-in waiting shows here by itself, at the top: one tap on Allow connects it
function waitingCard(){const c=M.coach;if(!c||!c.on)return '';const w=c.waiting||[],a=ui.answered&&Date.now()-ui.answered.at<60000?ui.answered:null;
  if(!w.length&&!a)return '';let h='<section class="card wait" id="wait">';
  if(a)h+='<p class="fresh" style="margin:0 0 '+(w.length?'10px':'0')+'" role="status">'+(a.say==='allow'?'Allowed: <b>'+esc(a.app)+'</b>. Go back to the app: it carries on by itself.':'Not allowed: <b>'+esc(a.app)+'</b>. Its sign-in page says so.')+'</p>';
  if(w.length){const many=w.length>1;
    h+='<h2>'+(many?w.length+' coach apps want to connect':'A coach app wants to connect')+'</h2>'+'<p class="fine" style="margin:0 0 8px">'+(many?'Check the number on your app\'s sign-in page and allow only yours.':'Only allow it if you started this in your coach app just now.')+'</p><ul>';
    w.forEach(x=>{h+='<li><b class="app">'+esc(x.app)+'</b><small>Goes back to '+esc(x.host)+' · started '+(x.minutes?x.minutes+' min ago':'just now')+(many?' · number <span class="nb">'+esc(x.number)+'</span>':'')+'</small>'+
      (x.known?'':'<p class="wn">This app goes back to an address we do not know. Only allow it if you started it yourself, just now.</p>')+
      '<div class="ccb"><button class="btn pri" data-wallow="'+esc(x.id)+'">Allow</button><button class="btn" data-wdeny="'+esc(x.id)+'">Not me</button></div></li>';});
    h+='</ul>';}
  return h+'</section>';}
function answerWaiting(id,say){const x=((M.coach||{}).waiting||[]).find(v=>v.id===id);if(!x)return;
  post(say==='allow'?'/today/coach-allow':'/today/coach-deny',{id:id}).then(ok=>{if(ok){ui.answered={app:x.app,say:say,at:Date.now()};render();}});}
// a quick look at what is waiting every 2 seconds while the page is in front (a small file on the service; no sheet read)
async function pollWaiting(){if(document.visibilityState!=='visible'||writes.length||dragging||!M.coach||!M.coach.on)return;
  try{const r=await fetch('/today/coach-waiting.json',{cache:'no-store',credentials:'same-origin'});if(!r.ok)return;const j=await r.json();
    if(j&&Array.isArray(j.waiting)&&JSON.stringify(j.waiting)!==JSON.stringify(M.coach.waiting||[])&&!writes.length&&!dragging){M.coach.waiting=j.waiting;render();}}catch(_){}}
setInterval(pollWaiting,2000);document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible')pollWaiting();});
setInterval(()=>{if(ui.answered&&Date.now()-ui.answered.at>60000){ui.answered=null;render();}},10000);
function copyText(id,b){const t=($(id)||{}).textContent||'';const done=()=>{const o=b.textContent;b.textContent='Copied';setTimeout(()=>{b.textContent=o;},1500);};
  if(navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(t).then(done,()=>fallbackCopy(t)&&done());return;}
  if(fallbackCopy(t))done();else err('Copy did not work here: press and hold the text to copy it.');}
function fallbackCopy(t){const a=document.createElement('textarea');a.value=t;a.setAttribute('readonly','');a.style.position='fixed';a.style.opacity='0';document.body.appendChild(a);
  a.select();a.setSelectionRange(0,t.length);let ok=false;try{ok=document.execCommand('copy');}catch(_){}a.remove();return ok;}
setInterval(()=>{if(ui.code&&Date.now()/1000>ui.code.until){ui.code=null;render();}},5000);
// ---------------------------------------------------------------- talking to the service
let errT=null;function err(t){let e=$('err');if(!e){e=document.createElement('div');e.id='err';e.className='err';e.setAttribute('role','alert');document.body.appendChild(e);}e.textContent=t;clearTimeout(errT);errT=setTimeout(()=>e.remove(),5000);}
// Each POST answers with a whole day. Send in order so no response can replace a later
// edit, and invalidate any poll that started before a tap, even if it returns after saving.
function post(path,body,key){
  revision++;
  return new Promise(resolve=>{
    writes.push({path,body,key,resolve});
    const preview=key&&ex(key);
    if(preview)redrawBar(preview);
    if(writes.length===1)sendWrites();
  });
}
async function sendWrites(){
  while(writes.length){
    const {path,body,key,resolve}=writes[0];
    // Give the 30-second page worker time to finish, but don't let a lost connection
    // block every later tap and the automatic refresh indefinitely.
    const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),35000);
    let ok=false;
    try{
      const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Today-Page':'1'},
        body:JSON.stringify({day:M.day,...body}),credentials:'same-origin',cache:'no-store',
        keepalive:!!key,signal:controller.signal});
      const j=await r.json();
      ok=!!(r.ok&&j&&j.ok&&(!key||j.day));
      if(ok){
        if(j.day)M=j.day;
        if(j.code)ui.code=j.code;
      }else err('Not saved: '+(j&&j.why?j.why:'the service said no ('+r.status+')'));
    }catch(_){err('Save not confirmed. Check your connection and try again.');}
    finally{clearTimeout(timeout);}
    writes.shift();
    if(!ok&&key&&!ui.fx[key])ui.fx[key]={edit:true};
    resolve(ok);
    render();
  }
}
function editingSetup(){
  const active=document.activeElement;
  return active?.matches('input,select')&&!active.closest('.movement');
}
async function poll(){
  if(document.visibilityState!=='visible'||writes.length||dragging||editingSetup())return;
  const started=revision;
  try{
    const r=await fetch('/today/data.json?day='+encodeURIComponent(M.day),{cache:'no-store',credentials:'same-origin'});
    if(!r.ok)return;
    const j=await r.json();
    // Hosted app grants can change without a workout or profile change.
    const grantsChanged=j?.coach?.tester && JSON.stringify(j.coach.apps)!==JSON.stringify(M.coach?.apps);
    if(j&&j.version&&(j.version!==M.version||grantsChanged)&&started===revision&&!dragging&&!editingSetup()){revision++;M=j;render();}
  }catch(_){}
}
setInterval(()=>{if(M.is_today)poll();},4000);document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible')poll();});
// ---------------------------------------------------------------- what a tap does
let dragging=false;
function findSet(rec){for(const e of M.exercises)for(const r of e.rows)if(r.done&&r.done.rec===rec)return r.done;return null;}
// a tap on a row marks it and draws its plates on the exercise's bar, in place: no row opens, nothing moves
function select(key,id){const e=ex(key);if(!e)return;ui.sel[key]=id;const card=$('ex-'+key);
  card.querySelectorAll('.row').forEach(li=>{const on=li.id===id;li.classList.toggle('sel',on);const b=li.querySelector('.rh');if(b)b.setAttribute('aria-pressed',on?'true':'false');});
  redrawBar(e);}
function redrawBar(e){const a=$('bar-'+e.key);if(!a)return;replaceWorkout(a,barArea(e));bindIn(a);}
function saveSetting(e,path,body){return post(path,{exercise:e.name,...body},e.key);}
function bindIn(root){
  root.querySelectorAll('[data-info]').forEach(b=>b.onclick=ev=>{ev.stopPropagation();const id=b.dataset.info;ui.info[id]=!ui.info[id];$('info-'+id).hidden=!ui.info[id];b.setAttribute('aria-expanded',ui.info[id]?'true':'false');});
  root.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>{const id=b.dataset.close;ui.info[id]=false;$('info-'+id).hidden=true;const ib=document.querySelector('[data-info="'+id+'"]');if(ib){ib.setAttribute('aria-expanded','false');ib.focus();}});
  root.querySelectorAll('[data-more]').forEach(d=>d.ontoggle=()=>{if(d.isConnected&&ui.fx[d.dataset.more])ui.fx[d.dataset.more].more=d.open;});
  root.querySelectorAll('[data-motion]').forEach(b=>b.onclick=()=>{const k=b.dataset.motion;ui.fx[k].edit=true;redrawBar(ex(k));});
  root.querySelectorAll('[data-cancelpart]').forEach(b=>b.onclick=()=>{const k=b.dataset.cancelpart;ui.fx[k].picking=false;redrawBar(ex(k));});
  root.querySelectorAll('[data-pause]').forEach(b=>b.onclick=()=>{
    const paused=ui.fx[b.dataset.pause].paused=b.parentNode.classList.toggle('paused');
    b.setAttribute('aria-label',(paused?'Play':'Pause')+' animation');b.textContent=paused?'▶':'Ⅱ';});
  root.querySelectorAll('[data-barpos]').forEach(b=>b.onclick=()=>{
    const e=ex(b.dataset.ex),pl=placeOf(e),cm=({left:-1,middle:0,right:1})[b.dataset.barpos]*M.edge_cm;
    if(!pl.set||cm!==pl.cm)saveSetting(e,'/today/placement',{on:'bar',cm,usb:pl.usb});});
  root.querySelectorAll('[data-on]').forEach(b=>b.onclick=()=>{
    const e=ex(b.dataset.ex),pl=placeOf(e),st=ui.fx[e.key];
    // Machine is only a menu. Never write an invented mount while choosing a part.
    if(b.dataset.on==='machine'){if(!isMachine(e.on)){st.picking=true;redrawBar(e);}return;}
    st.picking=false;
    if(b.dataset.on===e.on&&e.placement){redrawBar(e);return;}
    st.edit=moves(b.dataset.on);
    saveSetting(e,'/today/placement',b.dataset.on==='bar'?{on:'bar',cm:Math.round(pl.cm),usb:pl.usb}:{on:b.dataset.on});});
  root.querySelectorAll('[data-starts]').forEach(b=>b.onclick=()=>{const e=ex(b.dataset.ex);if(e&&(e.starts||'')!==b.dataset.starts)saveSetting(e,'/today/facts',{starts:b.dataset.starts});});
  root.querySelectorAll('[data-conc]').forEach(b=>b.onclick=()=>{const e=ex(b.dataset.ex);if(e&&(e.concentric_stated?e.concentric:'')!==b.dataset.conc)saveSetting(e,'/today/facts',{concentric:b.dataset.conc});});
  // (2026-12-09, today-facts-fold) open the folded settings in place (no request); Done folds them, and for an exercise
  // not asked before tells the service it has been asked (a choice made on the card does that too)
  root.querySelectorAll('[data-fxopen]').forEach(b=>b.onclick=()=>{const k=b.dataset.fxopen,e=ex(k);if(!e)return;ui.fx[k]={};redrawBar(e);const o=$('fx-'+k);if(o)o.scrollIntoView({block:'nearest'});});
  root.querySelectorAll('[data-machine]').forEach(i=>i.oninput=()=>{ui.machines[i.dataset.machine]=i.value;});
  root.querySelectorAll('[data-fxdone]').forEach(b=>b.onclick=()=>{const k=b.dataset.fxdone,e=ex(k);if(!e)return;ui.fx[k]=false;
    const machine=ui.machines[k];delete ui.machines[k];
    if(isMachine(e.on)&&machine!=null&&machine.trim()!==(e.placement?.machine||'')){
      saveSetting(e,'/today/facts',{machine:machine.trim()}).then(ok=>{if(!ok){ui.machines[k]=machine;ui.fx[k]={more:true};render();}});return;}
    if(!e.asked){b.disabled=true;saveSetting(e,'/today/facts',{asked:true});}else redrawBar(e);});
  root.querySelectorAll('[data-sides]').forEach(b=>b.onclick=()=>{const e=ex(b.dataset.sides);if(e)saveSetting(e,'/today/sides',{on:!e.sides});});
  root.querySelectorAll('[data-flip]').forEach(b=>b.onclick=()=>{if(b._dragged){b._dragged=false;return;}const e=ex(b.dataset.flip),pl=placeOf(e);saveSetting(e,'/today/placement',{on:'bar',cm:Math.round(pl.cm),usb:pl.usb==='right'?'left':'right'});});
  root.querySelectorAll('svg[data-svg]').forEach(dragger);}
function bind(){bindIn(document);
  document.querySelectorAll('[data-movement],[data-set-movement]').forEach(bindMovement);
  document.querySelectorAll('[data-fix]').forEach(b=>b.onclick=()=>{
    const rec=b.dataset.fix,s=findSet(rec);
    if(ui.fix[rec])delete ui.fix[rec];else ui.fix[rec]={...s.setup,exercise:s.exercise};
    render();document.querySelector('[data-correct="'+rec+'"]')?.scrollIntoView({block:'nearest'});
  });
  document.querySelectorAll('[data-correct]').forEach(bindCorrection);
  document.querySelectorAll('details[data-fold]').forEach(d=>d.ontoggle=()=>{ui.folds[d.dataset.fold]=d.open;});
  document.querySelectorAll('li.row').forEach(li=>{li.onclick=ev=>{if(ev.target.closest('a,button,form'))return;select(li.dataset.ex,li.id);};
    const b=li.querySelector('.rh');if(b)b.onkeydown=ev=>{if(ev.key==='Enter'||ev.key===' '){ev.preventDefault();select(li.dataset.ex,li.id);}};});
  document.querySelectorAll('[data-go]').forEach(b=>b.onclick=()=>{const k=b.dataset.go;if(b.dataset.slot)select(k,b.dataset.slot);const c=$('ex-'+k);if(c)c.scrollIntoView({block:'start',behavior:'smooth'});});
  const opener=(k,stepOpen)=>{const s=findSet(k);if(!s)return;if(!ui.ask[k])ui.ask[k]={v:startV(s),open:false,show:false};const a=ui.ask[k];
    a.side=!!s.sides;a.show=!a.show;a.open=a.show&&(stepOpen||(s.ask&&!s.hard));if(s.actual)a.v=s.sides?startV(s):s.actual.split('+').map(Number);render();if(a.show){const el=$('ask-'+k);if(el)el.scrollIntoView({block:'nearest'});}};
  document.querySelectorAll('[data-ask]').forEach(b=>b.onclick=()=>opener(b.dataset.ask,false));
  document.querySelectorAll('[data-change]').forEach(b=>b.onclick=()=>opener(b.dataset.change,true));
  document.querySelectorAll('[data-shut]').forEach(b=>b.onclick=()=>{const a=ui.ask[b.dataset.shut];if(a){a.show=false;a.open=false;}render();});
  document.querySelectorAll('[data-yes]').forEach(b=>b.onclick=()=>{const k=b.dataset.yes;const s=findSet(k);if(s){b.disabled=true;post('/today/answer',{recording:k,reps:runsOf(s).join('+')}).then(ok=>{if(ok&&ui.ask[k]){ui.ask[k].show=false;ui.ask[k].open=false;render();}});}});
  document.querySelectorAll('[data-other]').forEach(b=>b.onclick=()=>{const k=b.dataset.other,a=ui.ask[k];a.open=!a.open;render();});
  document.querySelectorAll('[data-inc],[data-dec]').forEach(b=>b.onclick=()=>{const k=b.dataset.inc||b.dataset.dec,j=+b.dataset.j,a=ui.ask[k];a.v[j]=Math.max(0,Math.min(99,a.v[j]+(b.dataset.inc?1:-1)));render();});
  document.querySelectorAll('[data-save]').forEach(b=>b.onclick=()=>{const k=b.dataset.save,a=ui.ask[k];b.disabled=true;post('/today/answer',{recording:k,reps:a.v.join('+')}).then(ok=>{if(ok){a.open=false;a.show=false;}render();});});
  document.querySelectorAll('[data-del]').forEach(b=>b.onclick=()=>{const k=b.dataset.del;ui.del[k]=!ui.del[k];render();if(ui.del[k]){const el=$('del-'+k);if(el)el.scrollIntoView({block:'nearest'});}});
  document.querySelectorAll('[data-delno]').forEach(b=>b.onclick=()=>{delete ui.del[b.dataset.delno];render();});
  document.querySelectorAll('[data-delyes]').forEach(b=>b.onclick=()=>{const k=b.dataset.delyes;b.disabled=true;post('/today/delete',{recording:k}).then(()=>{delete ui.del[k];render();});});
  document.querySelectorAll('[data-restore]').forEach(b=>b.onclick=()=>{b.disabled=true;post('/today/restore',{recording:b.dataset.restore});});
  document.querySelectorAll('[data-endnote]').forEach(b=>b.onclick=()=>{ui.endq[b.dataset.endnote]=true;render();});
  document.querySelectorAll('[data-endno]').forEach(b=>b.onclick=()=>{delete ui.endq[b.dataset.endno];render();});
  document.querySelectorAll('[data-endyes]').forEach(b=>b.onclick=()=>{const k=b.dataset.endyes;b.disabled=true;post('/today/end-note',{id:k}).then(()=>{delete ui.endq[k];});});
  document.querySelectorAll('[data-copy]').forEach(b=>b.onclick=()=>copyText(b.dataset.copy,b));
  document.querySelectorAll('[data-mkcode]').forEach(b=>b.onclick=()=>{b.disabled=true;post('/today/coach-code',{});});
  document.querySelectorAll('[data-wallow]').forEach(b=>b.onclick=()=>{b.disabled=true;answerWaiting(b.dataset.wallow,'allow');});
  document.querySelectorAll('[data-wdeny]').forEach(b=>b.onclick=()=>{b.disabled=true;answerWaiting(b.dataset.wdeny,'deny');});
  document.querySelectorAll('[data-cend]').forEach(b=>b.onclick=()=>{ui.endc[b.dataset.cend]=true;render();});
  document.querySelectorAll('[data-cendno]').forEach(b=>b.onclick=()=>{delete ui.endc[b.dataset.cendno];render();});
  document.querySelectorAll('[data-cendyes]').forEach(b=>b.onclick=()=>{const k=b.dataset.cendyes;b.disabled=true;post('/today/coach-end',{id:k}).then(()=>{delete ui.endc[k];});});
  document.querySelectorAll('[data-bar]').forEach(b=>b.onclick=()=>{const s=M.settings;post('/today/bar',{bar_lb:Math.max(0,Math.min(100,s.bar_lb+ +b.dataset.bar)),plates:s.plates});});
  document.querySelectorAll('[data-plate]').forEach(b=>b.onclick=()=>{const s=M.settings,p=+b.dataset.plate;const ps=s.plates.includes(p)?s.plates.filter(x=>x!==p):s.plates.concat([p]);post('/today/bar',{bar_lb:s.bar_lb,plates:ps});});}
// the stick is dragged along the bar with a thumb: a sideways move that starts on it drags; an up-and-down swipe scrolls
function dragger(svg){const e=ex(svg.dataset.svg);if(!e||e.on!=='bar')return;let st=null,pos=null;const pl=placeOf(e);
  const fb=svg.parentNode.querySelector('.flip');
  const cmAt=ev=>{const b=svg.getBoundingClientRect();return cmOf((ev.clientX-b.left)/b.width*VW);};
  const snap=c=>{c=Math.max(-M.edge_cm,Math.min(M.edge_cm,c));if(Math.abs(c)<4)c=0;if(Math.abs(Math.abs(c)-M.edge_cm)<4)c=Math.sign(c)*M.edge_cm;return c;};
  const show=c=>{pos=c;const g0=svg.querySelector('.stk');if(g0)g0.innerHTML=stickG(c,{usb:pl.usb,set:true});
    if(fb)fb.style.left=(sx(c)/VW*100).toFixed(2)+'%';
    document.querySelectorAll('[data-pos="'+e.key+'"]').forEach(p=>{p.textContent=posWords(e,{cm:c,usb:pl.usb,set:true});p.classList.remove('unset');});};
  // the same drag from the stick's drawing and from its button (the button is the easier thing to hold; a tap on it
  // flips): a sideways move drags, an up-and-down swipe scrolls the page. From the button the stick keeps its distance
  // to the finger, so it does not jump when the drag starts.
  const wire=(el,btn)=>{
    el.addEventListener('pointerdown',ev=>{const c=cmAt(ev);if(!btn&&Math.abs(c-pl.cm)>22)return;
      st={id:ev.pointerId,x:ev.clientX,y:ev.clientY,on:!btn&&ev.pointerType==='mouse',el:el,off:btn?pl.cm-c:0};
      if(st.on){el.setPointerCapture(ev.pointerId);dragging=true;show(snap(c));}});
    el.addEventListener('pointermove',ev=>{if(!st||ev.pointerId!==st.id||st.el!==el)return;if(!st.on){const dx=Math.abs(ev.clientX-st.x),dy=Math.abs(ev.clientY-st.y);
      if(dx>6&&dx>dy){st.on=true;dragging=true;try{el.setPointerCapture(ev.pointerId);}catch(_){}}else if(dy>8){st=null;return;}else return;}
      show(snap(cmAt(ev)+st.off));ev.preventDefault();});
    const end=()=>{const was=st&&st.on&&st.el===el;if(st&&st.el===el)st=null;if(!was)return;dragging=false;if(btn)el._dragged=true;
      if(pos!=null&&(Math.round(pos)!==Math.round(pl.cm)||!pl.set))saveSetting(e,'/today/placement',{on:'bar',cm:Math.round(pos),usb:pl.usb});
      else render();};
    el.addEventListener('pointerup',end);el.addEventListener('pointercancel',()=>{if(st&&st.el===el){st=null;dragging=false;render();}});
    el.addEventListener('touchmove',ev=>{if(st&&st.on&&st.el===el)ev.preventDefault();},{passive:false});};
  wire(svg,false);if(fb)wire(fb,true);}
render();
matchMedia('(prefers-color-scheme: dark)').addEventListener('change',render);
"""


JS = (JS_TEMPLATE.replace('__DAY_HEADER__', DAY_HEADER).replace('__EXERCISE_HEADING__', EXERCISE_HEADING)
      .replace('__USB_LABEL__', USB_LABEL).replace('__PLATE_RECTS__', PLATE_RECTS))


# app signs in through Google, so in place of "Coach apps" the page lists the apps connected to their account (the
# front's list) with End for each (POST /today/app-end, which the front answers), and a way to sign out of the page.
TESTER_APPS_JS = r"""function coachFold(){const c=M.coach;if(!c)return '';const a=c.apps||[],n=a.length,open=ui.folds.coach;
  let h='<details class="fold" data-fold="coach" id="coach"'+(open?' open':'')+'><summary><span>Connected apps <small>'+(n?n+' authorized':'none authorized')+'</small></span></summary><div>';
  h+='<p><a href="/today?setup=1">Get started with your coach</a> · <a href="#stick">Stick permissions and Bluetooth</a> · <a href="/today/relay">Separate relay page</a></p>';
  h+='<p>Apps authorized to use your workout log. Run whoami in your coach chat to check which account it uses.</p>';
  if(!n)h+='<p>No app authorized yet.</p>';
  else h+='<ul class="conns">'+a.map(x=>{const q=ui.endc[x.id];return '<li><b>'+esc(x.app)+'</b><small>authorized '+esc(x.since)+' · '+esc(x.id.slice(-4))+'</small>'+
      (q?'<div class="ctl"><button class="btn sm" data-aendyes="'+esc(x.id)+'">End this connection</button><button class="btn sm" data-cendno="'+esc(x.id)+'">Keep it</button></div>':'<button class="btn sm" data-cend="'+esc(x.id)+'">End…</button>')+'</li>';}).join('')+'</ul>';
  h+='<p class="fine">To add another app, use the MCP address in Get started.</p><button class="btn sm" data-signout="1">Sign out of this page</button>';
  return h+'</div></details>';}
document.addEventListener('click',ev=>{if(ev.target.closest('a[href="#stick"]'))document.getElementById('stick').open=true;
  const b=ev.target.closest('[data-aendyes],[data-signout]');if(!b)return;b.disabled=true;
  if(b.dataset.aendyes){const k=b.dataset.aendyes;post('/today/app-end',{id:k}).then(ok=>{delete ui.endc[k];if(ok)window.dispatchEvent(new Event('stick-apps-changed'));if(ok&&M.coach)M.coach.apps=(M.coach.apps||[]).filter(x=>x.id!==k);render();});return;}
  const out=()=>{location.href='/';};fetch('/signout',{method:'POST',headers:{'Content-Type':'application/json','X-Today-Page':'1'},body:'{}',credentials:'same-origin',cache:'no-store'}).then(out,out);});
"""


# Keep the standalone page's help unchanged. Signed-in workouts can also sync by phone.
TESTER_WORDS = dict(WORDS,
    exercise=dict(WORDS['exercise'], read=(
        'Tap a set to see its plates on the bar. Replay opens the recording. Tap the arrow beside Replay '
        'to see the plates, notes, speeds and setup for that set, change its rep count or delete it. '
        'Each little bar shows one rep. Taller means faster.')),
    next=dict(WORDS['next'], read=(
        'The plates shown go on each side of the bar, largest first. A set can arrive by Wi-Fi or through '
        'your phone. Up next changes when a saved set matches the plan. Tap Setup & sets to see the rows.')),
    epley=dict(WORDS['epley'], sub='The highest estimate from today’s working sets.',
               read=('For one rep we use the load. For more reps we use load × (1 + reps ÷ 30), rounded down. '
                     'When you train one side at a time, we use the smaller count.')))
TESTER_ABOUT = ABOUT[:3] + [
    'The stick measures movement. Reps can come from the plan or from your count. You can correct them on the set.',
    'History shows your saved workouts. Tap an exercise name to see earlier sessions and their replays.',
]


def service_words(text):
    """(Tester mode) words naming this machine say "the service" instead."""
    return text.replace('The service', 'The service').replace('the service', 'the service')


def tester_js():
    """The page's script for a tester: the apps fold in place of "Coach apps", and the service's words."""
    a = JS_TEMPLATE.index('function coachFold(){')
    b = JS_TEMPLATE.index('// (2026-12-11, connect-simpler) a coach app')
    from testers import dashboard
    js = JS_TEMPLATE[:a] + TESTER_APPS_JS + JS_TEMPLATE[b:]
    js = js.replace('__EXERCISE_HEADING__', 'dashboard.heading(e,cnt)', 1)
    js = js.replace('__DAY_HEADER__', 'let h=dashboard.overview();\n', 1)
    js = js.replace('__USB_LABEL__', dashboard.USB_LABEL).replace('__PLATE_RECTS__', dashboard.PLATE_RECTS)
    # Only the standalone day uses its original stats and next-set renderers.
    js = js[:js.index('function figTitle()')] + js[js.index('function anchorNow()'):]
    return service_words(dashboard.JS + js)


PLACEHOLDER = re.compile(r'__(?:DATA|WORDS|ABOUT|FACTLINE)__')


def page(model, tester=False):


    data = json.dumps(model, separators=(',', ':')).replace('</', '<\\/')
    title = 'Today' if model.get('is_today') else 'Training day %s' % model.get('day', '')
    sw = service_words if tester else (lambda t: t)

    # never filled in again
    fill = {'__DATA__': data,
            '__WORDS__': sw(json.dumps(TESTER_WORDS if tester else WORDS)).replace('</', '<\\/'),
            '__ABOUT__': sw(json.dumps(TESTER_ABOUT if tester else ABOUT)).replace('</', '<\\/'),
            '__FACTLINE__': json.dumps(FACT_LINE)}
    js = PLACEHOLDER.sub(lambda m: fill[m.group(0)], tester_js() if tester else JS, count=len(fill))
    shell, css = '<main id="app"><p>Loading…</p></main>', CSS
    if tester:
        from testers import dashboard, phone_relay
        shell = dashboard.shell(phone_relay.PANEL)
        css += dashboard.CSS
        js += '\ndashboard.start();' + phone_relay.dashboard_js()
        css += '''#stick fieldset{margin:8px 0;border:1px solid var(--line);border-radius:10px;min-width:0}
#stick label,#stick details summary{display:block;padding:10px 0;cursor:pointer}
#stick details summary{font-weight:650}#stick input{width:18px;height:18px;vertical-align:middle}
#stick output{display:block;margin:8px 0;font-size:14px}#stick small{display:block}
#stick-account{font-size:14px}#setup-account,#setup-apps{color:var(--ink);overflow-wrap:anywhere}
#setup{border-block:1px solid var(--line);margin:10px 0;padding:4px 0}
#stick #setup summary{display:flex;justify-content:space-between;gap:6px;min-height:44px;list-style:none}
#setup summary::-webkit-details-marker{display:none}
#setup summary::after{content:"+";color:var(--ink2)}#setup details[open]>summary::after,#setup[open]>summary::after{content:"−"}
#setup>details{border-top:1px solid var(--line)}
#setup>details[open]>summary{color:var(--acc)}
#setup p,#setup li{font-size:15px;line-height:1.45}#setup .btn{margin:0 0 8px}
#setup li{margin:0 0 6px}#setup ol{padding-left:22px}#setup p.fine{font-size:13px}
#setup .copy-text{background:var(--page);border-radius:10px;padding:10px;color:var(--ink);overflow-wrap:anywhere;user-select:all;-webkit-user-select:all}
#setup-next{border-left:3px solid var(--acc);padding:6px 10px;color:var(--ink);font-weight:550}'''
    return ('<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n<meta name="viewport" content="width=device-'
            'width, initial-scale=1, viewport-fit=cover">\n<meta name="robots" content="noindex">\n<title>%s</title>\n'
            '<style>%s</style></head><body>%s\n<noscript><p>This page needs '
            'JavaScript.</p></noscript><script>%s</script></body></html>\n' % (html.escape(title), css, shell, js))
