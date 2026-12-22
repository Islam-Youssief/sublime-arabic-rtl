"""Tests for RTL Assistant.

    python3 tests/run.py

Runs outside Sublime. The shaping module is plain Python; the editor-facing
modules are imported against a stub of the Sublime API, and the in-place
editing mode is driven through a fake view.
"""

import importlib
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
PKG_DIR = os.path.join(os.path.dirname(HERE), "ArabicRTL")
PKG_NAME = os.path.basename(PKG_DIR)
sys.path.insert(0, os.path.dirname(PKG_DIR))


# --------------------------------------------------------------------------
# enough of the Sublime API to import the editor-facing modules
# --------------------------------------------------------------------------

class Region(object):
    def __init__(self, a, b=None):
        self.a = a
        self.b = a if b is None else b

    def empty(self):
        return self.a == self.b


_sublime = types.ModuleType("sublime")
_sublime.Region = Region
_sublime.set_timeout = lambda fn, ms=0: fn()
_sublime.windows = lambda: []
_sublime.load_settings = lambda name: {}
_clipboard = [""]
_sublime.set_clipboard = lambda text: _clipboard.__setitem__(0, text)
_sublime.get_clipboard = lambda: _clipboard[0]
_sublime.CLASS_WORD_START = 1
_sublime.CLASS_WORD_END = 2
_sublime.CLASS_PUNCTUATION_START = 4
_sublime.CLASS_PUNCTUATION_END = 8
_sublime.CLASS_LINE_START = 64
_sublime.CLASS_LINE_END = 128
sys.modules["sublime"] = _sublime

_plugin = types.ModuleType("sublime_plugin")


class _Base(object):
    def __init__(self, view=None):
        self.view = view

    def is_visible(self):
        return True


_plugin.TextCommand = _Base
_plugin.WindowCommand = _Base
_plugin.EventListener = _Base
sys.modules["sublime_plugin"] = _plugin

shaper = importlib.import_module(PKG_NAME + ".lib.rtl_shaper")
inplace = importlib.import_module(PKG_NAME + ".rtl_inplace")


# --------------------------------------------------------------------------
# harness
# --------------------------------------------------------------------------

_failures = []
_count = [0]


def check(label, got, want):
    _count[0] += 1
    if got != want:
        _failures.append((label, got, want))
        print("   FAIL %-46s %r  want %r" % (label, got, want))
    else:
        print("   ok   %-46s %r" % (label, got))


def section(title):
    print("\n=== %s ===" % title)


def cps(text):
    return " ".join("%04X" % ord(ch) for ch in text)


def diff(old, new):
    limit = min(len(old), len(new))
    prefix = 0
    while prefix < limit and old[prefix] == new[prefix]:
        prefix += 1
    suffix = 0
    while suffix < limit - prefix and old[-1 - suffix] == new[-1 - suffix]:
        suffix += 1
    return prefix, old[prefix:len(old) - suffix], new[prefix:len(new) - suffix]


class Editor(object):
    """The buffer as the plugin models it: real text plus a caret."""

    def __init__(self, text=""):
        self.text = text
        self.caret = len(text)

    def visual(self):
        return shaper.to_visual_text(self.text)

    def anchor(self):
        return shaper.buffer_visual_caret(self.text, self.caret), self.caret

    def type(self, typed):
        at_visual, at_logical = self.anchor()
        old = self.visual()
        new = old[:at_visual] + typed + old[at_visual:]
        grew = len(new) - len(old)
        exact = (grew > 0
                 and new[:at_visual] == old[:at_visual]
                 and new[at_visual + grew:] == old[at_visual:])
        if exact:                       # plain typing at the caret
            logical = shaper.to_logical(new[at_visual:at_visual + grew])
            self.text = (self.text[:at_logical] + logical
                         + self.text[at_logical:])
            self.caret = at_logical + len(logical)
            return
        prefix, removed, inserted = diff(old, new)
        text, caret = shaper.apply_visual_buffer_edit(
            self.text, old, prefix, removed, inserted)
        self.text, self.caret = text, caret

    def backspace(self):
        if self.caret > 0:
            self.text = self.text[:self.caret - 1] + self.text[self.caret:]
            self.caret -= 1


# --------------------------------------------------------------------------
# 1. shaping
# --------------------------------------------------------------------------

section("contextual shaping")
for text, want in [
    ("سلام", "FEE1 FEFC FEB3"),              # lam-alef ligature
    ("ایران", "FEE5 FE8D FEAE FBFE FE8D"),
    ("می‌رود", "FEA9 FEED FEAD FBFD FEE3"),  # ZWNJ breaks the join
    ("کتاب", "FE8F FE8E FE98 FB90"),
    ("گلبرگ", "FB92 FEAE FE92 FEE0 FB94"),
    ("الله", "FEEA FEE0 FEDF FE8D"),
    ("مُحَمَّد", "FEAA FEE4 064E 0651 FEA4 064E FEE3 064F"),  # marks stay put
    ("", ""),
]:
    check(repr(text), cps(shaper.to_visual(text)), want)

section("the tables agree with Unicode")
try:
    import unicodedata
    tags = {"<isolated>": 0, "<final>": 1, "<initial>": 2, "<medial>": 3}
    derived = {}
    for low, high in ((0xFB50, 0xFDFF), (0xFE70, 0xFEFF)):
        for cp in range(low, high + 1):
            parts = unicodedata.decomposition(chr(cp)).split()
            if parts and parts[0] in tags and len(parts) == 2:
                base = chr(int(parts[1], 16))
                derived.setdefault(base, [None] * 4)[tags[parts[0]]] = chr(cp)
    wrong = [b for b, f in shaper._FORMS.items()
             if b != "ـ" and list(f) != derived.get(b)]
    check("every letter matches Unicode decomposition", wrong, [])
except ImportError:                      # pragma: no cover
    print("   skipped, no unicodedata")

# --------------------------------------------------------------------------
# 2. reordering
# --------------------------------------------------------------------------

section("bidirectional reordering")
check("brackets stay whole (rule N0)",
      shaper.to_visual("if (شرط) { کار }"), "if (ﻁﺮﺷ) { ﺭﺎﮐ }")
check("a function call inside RTL",
      shaper.to_visual("تابع foo(x) را صدا بزن"),
      "ﻥﺰﺑ ﺍﺪﺻ ﺍﺭ foo(x) ﻊﺑﺎﺗ")
check("digits keep their order",
      shaper.to_visual("سال ۱۴۰۳ بود"), "ﺩﻮﺑ ۱۴۰۳ ﻝﺎﺳ")
check("a pure LTR line is untouched",
      shaper.to_visual("def f(): return 1"), "def f(): return 1")
check("Hebrew reorders without shaping",
      shaper.to_visual("שלום עולם"), "םלוע םולש")

section("script coverage")
check("Arabic", shaper.to_visual("السلام عليكم"), "ﻢﻜﻴﻠﻋ ﻡﻼﺴﻟﺍ")
check("Urdu", shaper.to_visual("ٹماٹر"), "ﺮﭨﺎﻤﭨ")
check("Sindhi", shaper.to_visual("ڀولو"), "ﻮﻟﻮﭜ")
check("Uyghur", shaper.to_visual("ئۇيغۇر"), "ﺭﯘﻐﻳﯘﺋ")
check("no RTL detected in code", shaper.has_rtl("def f(): pass"), False)
check("RTL detected in a comment", shaper.has_rtl("# مقدار"), True)

# --------------------------------------------------------------------------
# 3. carets
# --------------------------------------------------------------------------

section("caret mapping")
line = "<html>این یک تست است</html>"
check("just past the opening tag stays there",
      shaper.logical_caret(line, 6, prefer="ltr"), 6)
check("before the closing tag is reachable",
      shaper.logical_caret(line, 20, prefer="ltr"), 20)
check("rendered just past the tag", shaper.visual_caret(line, 6), 6)
check("one step enters the run at its own start",
      shaper.step_caret(line, 6, True), 7)
check("a ligature has no interior position",
      shaper.step_caret("سلام", 1, True), 3)
check("direction after an English letter",
      shaper.caret_direction("سلام world", 10), "ltr")
check("a space does not drag it back",
      shaper.caret_direction("world سلام", 6), "ltr")

walk = [shaper.visual_caret(line, p) for p in range(len(line) + 1)]
check("every step moves somewhere new",
      [i for i, (a, b) in enumerate(zip(walk, walk[1:])) if a == b], [])

# --------------------------------------------------------------------------
# 4. editing
# --------------------------------------------------------------------------

section("typing")
for start, keys, want in [
    ("", "سلام دنیا", "سلام دنیا"),
    ("", "سلام world", "سلام world"),
    ("hello ", "دنیا", "hello دنیا"),
    ("", "salam دنیا ok", "salam دنیا ok"),
    ("# ", "کد foo() است", "# کد foo() است"),
    ("", "if (شرط) x=1", "if (شرط) x=1"),
    ("کتاب", "", "کتاب"),
]:
    editor = Editor(start)
    for key in keys:
        editor.type(key)
    check("type %r" % (keys or "nothing"), editor.text, want)

section("deleting")
editor = Editor()
for key in "سلام":
    editor.type(key)
editor.type("w")
editor.backspace()
check("backspace takes the English letter", editor.text, "سلام")
editor.backspace()
check("then the Arabic-script one", editor.text, "سلا")

section("edits expressed in visual order")
for text, label, mutate, want in [
    ("سلام دنیا", "delete the leftmost word", lambda v: v[4:], "سلام "),
    ("خط اول\nخط دوم", "edit the second line",
     lambda v: v.replace("ﻡﻭﺩ", "ﻡﻭﺩX"), "خط اول\nخط Xدوم"),
    ("x = 1  # مقدار", "edit the code half",
     lambda v: v.replace("x = 1", "x = 10"), "x = 10  # مقدار"),
    ("متن (test) ادامه", "no change round-trips", lambda v: v,
     "متن (test) ادامه"),
]:
    old = shaper.to_visual_text(text)
    prefix, removed, inserted = diff(old, mutate(old))
    got, _ = shaper.apply_visual_buffer_edit(text, old, prefix, removed,
                                             inserted)
    check(label, got, want)

# --------------------------------------------------------------------------
# 5. the in-place mode, driven through a fake view
# --------------------------------------------------------------------------

class Selection(list):
    def clear(self):
        del self[:]

    def add(self, region):
        self.append(region)


class FakeView(object):
    _next_id = [1]

    def __init__(self, text=""):
        self.text = text
        self._id = FakeView._next_id[0]
        FakeView._next_id[0] += 1
        self._sel = Selection([Region(0, 0)])
        self._settings = {}
        self.scratch = False
        self.dirty = False
        self.history = []

    def id(self):
        return self._id

    def size(self):
        return len(self.text)

    def substr(self, region):
        return self.text[region.a:region.b]

    def sel(self):
        return self._sel

    def show(self, point):
        pass

    def set_status(self, key, value):
        pass

    def erase_status(self, key):
        pass

    def is_scratch(self):
        return self.scratch

    def file_name(self):
        return None

    def name(self):
        return self.__dict__.get("title", "")

    def is_valid(self):
        return True

    def set_name(self, name):
        self.title = name

    def set_scratch(self, value):
        self.scratch = value

    def is_dirty(self):
        return self.dirty and not self.scratch

    def settings(self):
        owner = self

        class Settings(object):
            def get(self, key, default=None):
                return owner._settings.get(key, default)

            def set(self, key, value):
                owner._settings[key] = value

            def erase(self, key):
                owner._settings.pop(key, None)

        return Settings()

    def run_command(self, name, args=None):
        if name == "rtl_inplace_replace":
            self.history.append((self.text, self.dirty))
            self.text = args["text"]
            self.dirty = True
        elif name == "undo" and self.history:
            # toggling off an untouched file undoes the render, which is what
            # restores Sublime's own saved state as well as the text
            self.text, self.dirty = self.history.pop()

    def type_at_caret(self, typed):
        self.dirty = True
        point = self._sel[0].b
        self.text = self.text[:point] + typed + self.text[point:]
        self._sel.clear()
        self._sel.add(Region(point + len(typed)))
        inplace.handle_edit(self)

    def press_arrow(self, listener, forward, by="characters"):
        point = max(0, min(self._sel[0].b + (1 if forward else -1),
                           len(self.text)))
        self._sel.clear()
        self._sel.add(Region(point))
        listener.on_post_text_command(self, "move",
                                      {"by": by, "forward": forward})


section("in-place mode")
view = FakeView("سلام دنیا")
inplace.turn_on(view)
state = inplace.state_of(view)
check("the tab shows the rendering", view.text,
      shaper.to_visual_text("سلام دنیا"))
check("the real text is kept beside it", state.logical, "سلام دنیا")

view = FakeView("")
inplace.turn_on(view)
state = inplace.state_of(view)
for key in "سلام world":
    view.type_at_caret(key)
check("typing lands in the real text", state.logical, "سلام world")

check("undo takes back one character", (inplace._undo(view, state),
                                        state.logical)[1], "سلام worl")
check("redo returns it", (inplace._redo(view, state), state.logical)[1],
      "سلام world")
for _ in range(10):
    inplace._undo(view, state)
check("all the way back", (state.logical, view.text), ("", ""))
for _ in range(10):
    inplace._redo(view, state)
check("and forward again", state.logical, "سلام world")

view = FakeView("")
view._settings["rtl_undo_by"] = "word"
inplace.turn_on(view)
state = inplace.state_of(view)
for key in "سلام world":
    view.type_at_caret(key)
check("by word when set so: undo steps back a word", (inplace._undo(view, state),
                                 state.logical)[1], "سلام ")
check("and again", (inplace._undo(view, state), state.logical)[1], "سلام")
check("redo returns it", (inplace._redo(view, state), state.logical)[1],
      "سلام ")

view = FakeView("سلام دنیا")
inplace.turn_on(view)
state = inplace.state_of(view)
state.caret = len(state.logical)
inplace._place_caret(view, state)
inplace.delete(view, state, False, True)
check("ctrl+backspace takes a whole word", state.logical, "سلام ")

listener = inplace.RtlInplaceListener()
view = FakeView("سلام دنیا")
inplace.turn_on(view)
state = inplace.state_of(view)
seen = [state.caret]
for _ in range(5):
    view.press_arrow(listener, False)
    seen.append(state.caret)
check("left arrow reads on through the text", seen, [0, 1, 3, 4, 5, 6])
for _ in range(5):
    view.press_arrow(listener, True)
    seen.append(state.caret)
check("right arrow goes back", seen[6:], [5, 4, 3, 1, 0])

view = FakeView("سلام ab دنيا\nنص")
inplace.turn_on(view)
state = inplace.state_of(view)
spots = [view._sel[0].b]
for _ in range(11):
    view.press_arrow(listener, False)
    spots.append(view._sel[0].b)
check("left arrow never jumps back, even through English", spots,
      sorted(spots, reverse=True))
view.press_arrow(listener, False)
check("and goes on to the next line at the end", state.caret, 13)

view = FakeView("سلام دنیا")
inplace.turn_on(view)
state = inplace.state_of(view)
inplace.turn_off(view)
check("toggling off restores the real text", view.text, "سلام دنیا")
check("no state is left behind", inplace.state_of(view), None)

section("the unsaved marker tracks the file, not the rendering")
view = FakeView("سلام دنیا")
inplace.turn_on(view)
state = inplace.state_of(view)
check("a clean file stays clean once rendered", view.is_dirty(), False)
view.type_at_caret("!")
check("a real edit shows as unsaved", view.is_dirty(), True)
inplace._undo(view, state)
check("undoing back to the saved text clears it", view.is_dirty(), False)

view = FakeView("سلام")
view.dirty = True
inplace.turn_on(view)
check("a file that was already modified stays so", view.is_dirty(), True)

section("auto-render reacts to text typed, not only text opened")
_sublime.load_settings = lambda name: {"rtl_auto_render": True}
inplace._states.clear()
inplace._auto_declined.clear()

plain = FakeView("def handler(): pass")
inplace.consider_auto(plain)
check("a file with no RTL is left alone", inplace.state_of(plain), None)

# the same view once right-to-left text is typed into it
plain.text = "def handler(): pass  # مقدار"
inplace.consider_auto(plain)
check("and rendered once such text appears",
      inplace.state_of(plain) is not None, True)

# a deliberate toggle off must outrank the setting
off = FakeView("سلام")
inplace.consider_auto(off)
check("auto-rendered on open", inplace.state_of(off) is not None, True)
inplace.turn_off(off)
inplace.consider_auto(off)
check("stays off after being turned off by hand",
      inplace.state_of(off), None)

_sublime.load_settings = lambda name: {}
inplace._states.clear()
inplace._auto_declined.clear()

section("the right-click entry earns its place; the palette entry is always there")


def context_visible(view):
    return inplace.RtlToggleContextCommand(view).is_visible()


def palette_visible(view):
    return inplace.RtlToggleCommand(view).is_visible()


code = FakeView("def handler(): pass")
check("hidden on a file with no RTL", context_visible(code), False)
check("but the palette still offers it", palette_visible(code), True)

rtl = FakeView("سلام دنیا")
check("shown on a file with RTL", context_visible(rtl), True)

inplace.turn_on(rtl)
check("and still shown once rendered, to turn it off",
      context_visible(rtl), True)
inplace.turn_off(rtl)

# has_rtl reads only the head of a buffer, so this is the case the always-on
# palette entry exists for: the feature is needed and cannot be detected
deep = FakeView("x" * shaper.RTL_SCAN_LIMIT + "سلام")
check("hidden when the RTL text is past the scanned head",
      context_visible(deep), False)
check("and the palette is how you reach it", palette_visible(deep), True)

inplace._states.clear()
inplace._auto_declined.clear()

section("copying yields the real characters")
for text, span, want in [
    ("سلام دنیا", (0, 4), "دنیا"),
    ("سلام دنیا", None, "سلام دنیا"),
    ("سلام world دنیا", (0, 4), "دنیا"),
    ("خط اول\nخط دوم", None, "خط اول\nخط دوم"),
]:
    visual = shaper.to_visual_text(text)
    start, end = span or (0, len(visual))
    got = shaper.visual_span_to_logical(text, start, end)
    check("select %r of %r" % (span or "all", text), got, want)
    check("  and no display forms in it",
          [c for c in got if 0xFB50 <= ord(c) <= 0xFEFF], [])

view = FakeView("سلام دنیا")
inplace.turn_on(view)
state = inplace.state_of(view)
listener_cb = inplace.RtlInplaceListener()
view._sel.clear()
view._sel.add(Region(0, 4))                  # the leftmost word on screen
ret = listener_cb.on_text_command(view, "copy", {})
check("copy is taken over", ret, ("rtl_inplace_noop", {}))
check("the clipboard holds the real text", _sublime.get_clipboard(), "دنیا")

view._sel.clear()
view._sel.add(Region(0, 4))
listener_cb.on_text_command(view, "cut", {})
check("cut removes it from the real text", state.logical, "سلام ")
check("and copies the real text", _sublime.get_clipboard(), "دنیا")

section("toggling off always restores the real text")
restored = FakeView(shaper.to_visual_text("سلام دنیا"))
restored._settings[inplace.INPLACE_FLAG] = True
restored._settings[inplace.SHADOW_SETTING] = "سلام دنیا"
restored.history = []                        # a restored session has no history
_sublime.windows = lambda: [types.SimpleNamespace(views=lambda: [restored])]
inplace._states.clear()
inplace.plugin_loaded()
inplace.turn_off(restored)
check("even with no undo history to fall back on",
      restored.text, "سلام دنیا")
_sublime.windows = lambda: []

section("a stale mark must not re-enable the mode")
_sublime.windows = lambda: [types.SimpleNamespace(views=lambda: [stale, genuine])]

# a view that was closed and restored: the flag lingers, the text is ordinary
stale = FakeView("سلام دنیا")
stale._settings[inplace.INPLACE_FLAG] = True
stale._settings[inplace.SHADOW_SETTING] = "something else entirely"

# a view that really was rendered when the plugin reloaded
genuine = FakeView(shaper.to_visual_text("سلام دنیا"))
genuine._settings[inplace.INPLACE_FLAG] = True
genuine._settings[inplace.SHADOW_SETTING] = "سلام دنیا"

inplace._states.clear()
inplace.plugin_loaded()
check("a stale mark is not adopted", inplace.state_of(stale), None)
check("and the mark is cleared",
      stale._settings.get(inplace.INPLACE_FLAG), None)
check("the buffer is left as it was", stale.text, "سلام دنیا")
check("a genuine rendering is adopted",
      inplace.state_of(genuine).logical, "سلام دنیا")

# closing must not leave the mark behind for a restored session
view = FakeView("سلام دنیا")
inplace.turn_on(view)
listener_close = inplace.RtlInplaceListener()
listener_close.on_pre_close(view)
check("closing restores the real text", view.text, "سلام دنیا")
check("closing clears the mark",
      view._settings.get(inplace.INPLACE_FLAG), None)

section("nothing display-only can reach disk")
view = FakeView("سلام world")
inplace.turn_on(view)
state = inplace.state_of(view)
listener.on_pre_save(view)
check("what is written is the real text", view.text, "سلام world")
check("with no presentation forms",
      [c for c in view.text if 0xFB50 <= ord(c) <= 0xFEFF], [])

section("wrapped lines")
rows = importlib.import_module(PKG_NAME + ".lib.rtl_rows")
wrap = rows.Wrap({}, 10, 90)            # nine characters to a row
line = "واحد اثنان ثلاثة"
check("breaks between words, in reading order", wrap.rows(line),
      [(0, 5), (5, 11), (11, 16)])
visual = shaper.to_visual(line, wrap)
check("the first word is on the first row", shaper.to_logical(visual[:4]),
      "دحاو")
check("the start of the text is the right edge of row one",
      shaper.visual_caret(line, 0, wrap), 4)
check("the start of row two is its right edge",
      shaper.visual_caret(line, 5, wrap), 10)
check("the end is the left edge of the last row",
      shaper.visual_caret(line, 16, wrap), 11)
check("clicking the right edge of row one", shaper.logical_caret(
    line, 4, wrap, "rtl"), 0)
check("clicking the left edge of row two", shaper.logical_caret(
    line, 5, wrap, "rtl"), 10)
check("copying it all gives the text", shaper.visual_span_to_logical(
    line, 0, len(visual), wrap), line)
check("a word wider than the row is cut", wrap.rows("ا" * 25),
      [(0, 9), (9, 18), (18, 25)])
check("each row reaches the right edge", rows.spacers(line, wrap, 120),
      [(0, 80), (4, 60), (10, 70)])
check("English is not moved, an empty line follows its paragraph",
      rows.spacers("abc\n\nنص\n\nabc", wrap, 120), [(5, 100), (8, 120)])

check("two changes merge into the stretch they touched",
      [rows.merge(None, (3, 0, 1)), rows.merge((3, 0, 1), (1, 4, 4)),
       rows.merge((5, 2, 0), (9, 1, 3))],
      [(3, 0, 1), (1, 3, 4), (5, 7, 7)])
check("spacers outside a change stay", rows.unchanged(
    [(0, 9), (10, 5), (20, 7)], [(0, 9), (10, 4), (21, 7)], (10, 0, 1)),
      (1, 1))

mixed = "نص قبل Sublime Text ثم نص بعد"
class Fixed(object):                    # a window that is always this wide
    def __init__(self, limit):
        self.made = rows.Wrap({}, 10, limit)
    wrap = lambda self: self.made
    measure = lambda self, visual: False
    place = clear = lambda self, *args: None

for limit in (90, 150, 200, 900):
    for right in (False, True):
        view = FakeView("ab\n" + mixed + "\nxy")
        inplace.turn_on(view)
        state = inplace.state_of(view)
        state.aligner = Fixed(limit)
        state.caret = 3 + (len(mixed) if right else 0)
        inplace._render(view, state)
        spots = [view._sel[0].b]
        while 3 <= state.caret <= 3 + len(mixed) and len(spots) < 99:
            view.press_arrow(listener, right)
            spots.append(view._sel[0].b)
        text_len = len(shaper.to_visual(mixed, state.wrap))
        hung = sum(row[2] for row in shaper.visual_rows(mixed, state.wrap)[2])
        check("arrows cross every glyph once, %d wide, right=%s"
              % (limit, right), (len(set(spots)), len(spots), state.caret),
              (text_len - hung + 2 + (hung if hung else 0),) * 2
              + ((2,) if right else (3 + len(mixed) + 1,)))

section("tab names")
view = FakeView("سلام دنيا\nسطر")
view._settings["set_unsaved_view_name_for_syntax"] = True
view._settings["auto_name"] = view.title = "ﺎﻴﻧﺩ ﻡﻼﺳ"
inplace.turn_on(view)
state_of_tab = inplace.state_of(view)
check("the tab shows the rendering, held left to right", view.name(),
      "\u202d" + shaper.to_visual("سلام دنيا") + "\u202c")
inplace._name_tab(view, state_of_tab.logical, for_file=True)
check("the save dialog is offered the real text", view.name(), "سلام دنيا")
listener.on_activated(view)
check("and the tab gets its name back", view.name()[0], "\u202d")
check("and Sublime keeps off it",
      view._settings.get("set_unsaved_view_name"), False)
view.set_name("notes")
view.type_at_caret("!")
check("a name given on purpose stays", view.name(), "notes")
inplace.turn_off(view)
check("Sublime names it again afterwards",
      "set_unsaved_view_name" in view._settings, False)
view = FakeView("سلام")
inplace.turn_on(view)
check("not named where Sublime would not", view.name(), "")

import tempfile
with tempfile.TemporaryDirectory() as folder:
    for taken in (False, True):
        view = FakeView("سلام")
        view._settings["set_unsaved_view_name_for_syntax"] = True
        inplace.turn_on(view)
        path = os.path.join(folder, view.name() + ".txt")
        open(path, "w").close()
        view.file_name = lambda: path
        view.moved = None
        view.retarget = lambda new: setattr(view, "moved", new)
        listener.on_post_save(view)
        real = os.path.join(folder, "سلام.txt")
        if not taken:
            check("a file saved under the display name gets the real one",
                  (os.listdir(folder), view.moved), (["سلام.txt"], real))
        else:
            check("but never replaces another file",
                  (len(os.listdir(folder)), view.moved), (2, None))

check("lam and alef are kept apart in a name", inplace._shown_name("عالم"),
      "\u202d\ufee2\ufedf\u200c\ufe8e\ufecb\u202c")

section("right ctrl + right shift")
chords = importlib.import_module(PKG_NAME + ".lib.key_chord")
for label, keys, want in [
    ("pressed and let go", "c cs s -", 1),
    ("the other order", "s cs cs c -", 1),
    ("twice", "c cs - s cs -", 2),
    ("shift tapped twice with ctrl held toggles once", "c cs c cs c -", 1),
    ("with another key it is a shortcut", "c cs csx cs c -", 0),
    ("one of them alone", "c - s -", 0),
]:
    chord = chords.Chord()
    fired = sum(chord.feed("c" in k, "s" in k, lambda: "x" in k)
                for k in keys.split())
    check(label, fired, want)

section("saving")
view = FakeView("نص  \nقديم  \nنص")
view._settings.update({"trim_trailing_white_space_on_save": True,
                       "trim_only_modified_white_space": True,
                       "ensure_newline_at_eof_on_save": True})
inplace.turn_on(view)
state = inplace.state_of(view)
state.caret = 4
inplace._place_caret(view, state)
view.type_at_caret(" ")
listener.on_pre_save(view)
check("edited lines are trimmed, others not, last line ends",
      view.text, "نص\nقديم  \nنص\n")
listener.on_post_save(view)
inplace._undo(view, state)
check("and undo takes that back", state.logical, "نص   \nقديم  \nنص")

view = FakeView("نص  ")
inplace.turn_on(view)
state = inplace.state_of(view)
listener.on_pre_save(view)
view.text = "نص\n"                      # what Sublime's own save hooks do
listener.on_post_save(view)
check("trimmed spaces stay trimmed", state.logical, "نص\n")
check("and the file counts as saved", view.is_dirty(), False)

view.text = "ملف جديد"                  # changed by another program
listener.on_reload(view)
check("a reload replaces the text", state.logical, "ملف جديد")

box = FakeView("سلام")
box._settings.update({"is_widget": True, "rtl_auto_render": True})
inplace.consider_auto(box)
check("find boxes are left alone", inplace.state_of(box), None)

# --------------------------------------------------------------------------

print("\n%d checks, %d failed" % (_count[0], len(_failures)))
for label, got, want in _failures:
    print("  FAILED %s: %r want %r" % (label, got, want))
sys.exit(1 if _failures else 0)
