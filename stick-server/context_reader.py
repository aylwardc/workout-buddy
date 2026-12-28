"""Read formatted values under the existing per-account lock. Fall back to the full reader on layout changes."""
import coach_history
import sheet
import sheets_api

_ACTION = 'context_values'
_SETS = "'Sets'"


def register():
    # Run inside the service Door's existing per-account lock and refusal handling.
    sheets_api.HANDLERS[_ACTION] = _values


def _values(book, query):
    if not all(book.by_name(tab) for tab in ('Sets', 'Reps')):
        return None
    ranges = query['ranges']
    data = book.api.call('GET', '/values:batchGet', dict(
        ranges=ranges, majorDimension='ROWS', valueRenderOption='FORMATTED_VALUE'))
    parts = data.get('valueRanges') or []
    if data.get('spreadsheetId') != book.api.sheet or len(parts) != len(ranges):
        raise sheets_api.Refused(0, 'incomplete context read')
    return [part.get('values') or [] for part in parts]


def _get(writer, ranges):
    try:
        result = writer._door.answer(dict(action=_ACTION, ranges=ranges))
    except sheets_api.Refused as exc:
        if exc.status == 400:
            return None  # e.g. a renamed tab. Let normal get_sets handle it.
        raise sheet.SheetError('Could not read set context.') from None
    if isinstance(result, dict):  # Door rejected a malformed response.
        raise sheet.SheetError('Could not read set context.')
    return result


def _table(writer, name, header, rows):
    # Match Book.grid padding and the service adapter's legacy column aliases.
    header = list(map(str, header))
    width = len(header)
    cells = [list(map(str, r[:width])) + [''] * max(0, width-len(r)) for r in rows]
    names, body = writer._in(name, header, cells)
    coach_history.check_headers(sheet, name, names)
    return [dict(zip(names, r)) for r in body]


def _sets(writer, values):
    return sheet.live(_table(writer, 'Sets', values[0], values[1:])) if values else []


def _projected(writer, render):
    # Exercise, Rep, Mean speed | Note, Recording, Eccentric time | Side, Eccentric speed.
    # Verify the complete header in the same batch, including legacy aliases at the end.
    groups = [(2, 7), (11, 14), (20, 23)]
    ranges = ["'Reps'!C:G", "'Reps'!L:N", "'Reps'!U:W"]
    parts = _get(writer, [_SETS, "'Reps'!1:1", *ranges])
    if parts is None:
        return render()
    values, header, *blocks = parts
    names = sheet.TABLES['Reps']['headers']
    if header != [names] or any(not block or block[0] != names[lo:hi]
                               for block, (lo, hi) in zip(blocks, groups)):
        return render()
    sets = _sets(writer, values)

    def selected(ids):
        reps = []
        # Each range trims its own trailing blanks. Join by row number, never by zip.
        for i, line in enumerate(blocks[1][1:], 1):
            if len(line) >= 2 and line[1] in ids:
                rep = {}
                for block, (lo, hi) in zip(blocks, groups):
                    cells = block[i] if i < len(block) else []
                    rep.update(zip(names[lo:hi], cells + [''] * (hi-lo-len(cells))))
                reps.append(rep)
        return sheet.live(reps)

    return render(dict(Sets=sets, Reps=selected))


def fetch(render):
    writer = sheet._need()
    if not isinstance(writer, sheet.GoogleSheetsWriter):
        return render()
    return _projected(writer, render)
