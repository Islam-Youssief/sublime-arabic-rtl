"""Right-aligns a rendered view, without putting anything in its text.

Sublime has no right-aligned text. What it does have is phantoms: blank inline
ones, one per right-to-left row, push the text over to the right-hand edge.
They are not part of the buffer, so they are never saved, copied or searched.

Placing them needs the width of every glyph. Sublime reports where characters
are drawn, so each glyph is measured once per font and remembered.
"""

import sublime

from .lib.rtl_rows import Wrap, spacers, unchanged

PHANTOM_KEY = "rtl_align"
SPACER = ('<body style="margin:0;padding:0"><div style="margin:0;'
          'padding:0 0 0 %dpx"></div></body>')

# Phantoms are laid out one at a time by Sublime, so very long documents are
# reordered but left at the left-hand side.
MAX_SPACERS = 4000

_widths = {}        # font key -> {glyph: pixels}
_extra = {}         # font key -> pixels Sublime adds around every phantom
_wraps = {}         # last Wrap per (font key, limit, glyphs known)


def _font_key(view):
    settings = view.settings()
    return (settings.get("font_face"), settings.get("font_size"),
            str(settings.get("font_options")), view.em_width())


def metrics(view):
    """Everything the layout depends on; None while the view has no size, as
    with a tab that has not been shown yet."""
    if not hasattr(view, "viewport_extent"):
        return None
    em = view.em_width()
    width = view.viewport_extent()[0]
    if em <= 0 or width < em * 12:
        return None
    settings = view.settings()
    wraps = settings.get("word_wrap")
    if wraps == "auto":
        wraps = not view.match_selector(0, "source")
    column = settings.get("wrap_width") or 0
    if wraps and column:
        width = min(width, column * em)
    return (_font_key(view), int(width), bool(wraps))


class Aligner(object):
    """The spacers of one view."""

    def __init__(self, view):
        self.view = view
        view.erase_phantoms(PHANTOM_KEY)    # left by an earlier load
        self.ids = []                       # phantom ids, as in placed
        self.metrics = None
        self.placed = []

    def wrap(self):
        """The Wrap to render with now, or 'auto' when there is no layout."""
        self.metrics = metrics(self.view)
        if self.metrics is None:
            return 'auto'
        font, width, wraps = self.metrics
        em = font[3]
        known = _widths.setdefault(font, {})
        # two characters short of the target, so that the spacer in front of
        # even the fullest row is too wide to stay on the row above it
        limit = width - 4 * em if wraps else None
        key = (font, limit, len(known))
        if key not in _wraps:
            if len(_wraps) > 32:
                _wraps.clear()
            _wraps[key] = Wrap(known, em, limit)
        return _wraps[key]

    def measure(self, visual):
        """Learn the glyphs of `visual`, which is what the view now holds.
        True when that found any, so the caller must render again."""
        if self.metrics is None:
            return False
        known = _widths[self.metrics[0]]
        unseen = set(visual) - set(known) - {'\n', '\t'}
        if not unseen:
            return False
        blocked = set(at for at, _ in self.placed)
        found = False
        for ch in unseen:
            at = visual.find(ch)
            for _ in range(20):
                if at < 0:
                    break
                if at not in blocked and at + 1 not in blocked:
                    x, y = self.view.text_to_layout(at)
                    x2, y2 = self.view.text_to_layout(at + 1)
                    if y == y2 and x2 >= x:
                        known[ch] = x2 - x
                        found = True
                        break
                at = visual.find(ch, at + 1)
        return found

    def place(self, logical, wrap, change):
        """`change`: the stretch of the buffer touched since the last call, as
        (offset, length removed, length inserted), or None."""
        if self.metrics is None:
            return
        font, width, _ = self.metrics
        wanted = spacers(logical, wrap, width - 2 * font[3])
        if len(wanted) > MAX_SPACERS:
            wanted = []
        head, tail = unchanged(self.placed, wanted,
                               change or (float("inf"), 0, 0))
        self._swap(wanted, head, tail)
        if font not in _extra and self._calibrate(font):
            self._swap(wanted, 0, 0)

    def _swap(self, wanted, head, tail):
        """Replace all spacers but the first `head` and the last `tail`."""
        extra = _extra.get(self.metrics[0], 0)
        stop = len(self.ids) - tail
        for pid in self.ids[head:stop]:
            self.view.erase_phantom_by_id(pid)
        self.ids[head:stop] = [
            self.view.add_phantom(PHANTOM_KEY, sublime.Region(at),
                                  SPACER % max(0, int(round(px - extra))),
                                  sublime.LAYOUT_INLINE)
            for at, px in wanted[head:len(wanted) - tail]]
        self.placed = wanted

    def _calibrate(self, font):
        """Compare where a spacer put its row with where it should have."""
        for at, px in self.placed:
            if at and self.view.substr(at - 1) != '\n':
                continue                # only a spacer that opens a line
            x = self.view.text_to_layout(at)[0]
            if x >= px:
                _extra[font] = x - px
                return x > px
            return False
        return False

    def stale(self):
        """Has the window been resized, or the font changed?"""
        now = metrics(self.view)
        return now is not None and now != self.metrics

    def clear(self):
        self.view.erase_phantoms(PHANTOM_KEY)
        self.placed, self.ids = [], []
