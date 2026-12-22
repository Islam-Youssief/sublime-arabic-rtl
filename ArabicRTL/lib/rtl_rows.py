"""Where a rendered line wraps, and how much space puts each row at the right.

Plain Python, no Sublime imports, so it can be checked outside the editor.
"""

from functools import lru_cache

from .rtl_shaper import visual_rows


class Wrap(object):
    """How wide the view is and how wide each glyph is.

    Passed wherever rtl_shaper takes a `direction`: it means "auto", plus wrap
    points. Immutable once made, and hashed by identity, so the shaper's
    per-line caches stay valid for as long as one of these is in use.
    """

    def __init__(self, widths, default, limit=None):
        self._widths = dict(widths)
        self._default = default
        self._limit = limit             # widest row in pixels; None: no wrap

    def width(self, text):
        get = self._widths.get
        default = self._default
        return sum(get(ch, default) for ch in text)

    def rows(self, shaped):
        limit = self._limit
        n = len(shaped)
        if limit is None or self.width(shaped) <= limit:
            return [(0, n)]
        rows = []
        start = 0           # first character of this row
        used = 0.0          # its width so far
        space = -1          # just after the last place it could break
        after = 0.0         # width since that place
        i = 0
        while i < n:
            ch = shaped[i]
            wide = self._widths.get(ch, self._default)
            if ch == ' ':
                used += wide
                space, after = i + 1, 0.0
            elif used + wide > limit and i > start:
                cut, used = (space, after) if space > start else (i, 0.0)
                rows.append((start, cut))
                start, space = cut, -1
                used += wide
                after = used
            else:
                used += wide
                after += wide
            i += 1
        rows.append((start, n))
        return rows


@lru_cache(maxsize=32768)
def _line_spacers(line, wrap, target):
    """-> (base level, visual length, ((offset in line, pixels), ...))"""
    base, visual, rows = visual_rows(line, wrap)
    out = []
    hung = 0
    room = 0
    for index, (start, end, hang) in enumerate(rows):
        width = wrap.width(visual[start:end - hang])
        lead = wrap.width(' ') if hung else 0
        if base == 1:
            out.append((start - (1 if hung else 0),
                        max(0, target - width - lead)))
        elif index:
            # A left-to-right row keeps its place at the left. It needs
            # pushing down only when its first word, which may be another one
            # after reordering, would still fit on the row above.
            first = visual[start:end].split(' ')[0]
            if wrap.width(first) + lead <= room:
                out.append((rows[index - 1][1] - hung, room))
        hung = hang
        room = target - width
    return base, len(visual), tuple(out)


def spacers(text, wrap, target):
    """-> [(visual offset, pixels)]: the blank space that right-aligns every
    right-to-left row of `text` against `target`.

    On a wrapped row the spacer goes in front of the space the line broke at:
    Sublime then breaks right there, and a caret at the start of the row is
    drawn on that row instead of at the end of the one above.
    """
    out = []
    offset = 0
    after_rtl = False       # an empty line continues the paragraph above it
    for line in text.split('\n'):
        if line:
            base, length, found = _line_spacers(line, wrap, target)
            after_rtl = base == 1
            for at, pixels in found:
                out.append((offset + at, pixels))
            offset += length + 1
        else:
            if after_rtl:
                out.append((offset, target))
            offset += 1
    return out


def merge(first, second):
    """Two text changes in a row, as the one stretch they touched. Each is
    (offset, length removed, length inserted); `first` may be None."""
    if first is None:
        return second
    at, removed, inserted = first
    at2, removed2, inserted2 = second
    start = min(at, at2)
    old_end, new_end = at + removed, at + inserted
    beyond = max(0, at2 + removed2 - new_end)
    old_end += beyond
    new_end += beyond + inserted2 - removed2
    return start, old_end - start, new_end - start


def unchanged(old, new, change):
    """How many entries at the start and at the end of two spacer lists are
    the same ones, given the text change (offset, removed, inserted) between
    them. Sublime moves phantoms along with the text, so those can stay."""
    at, removed, inserted = change
    delta = inserted - removed
    limit = min(len(old), len(new))
    head = 0
    while head < limit and old[head] == new[head] and old[head][0] < at:
        head += 1
    tail = 0
    while tail < limit - head:
        (was, px), (now, px2) = old[-1 - tail], new[-1 - tail]
        if px != px2 or was + delta != now or was <= at + removed:
            break
        tail += 1
    return head, tail
