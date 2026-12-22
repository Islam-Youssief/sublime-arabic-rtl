"""Right-to-left rendering applied to a file's own tab, with no second view.

While this is on, the buffer holds the visual form and the real text lives in a
shadow beside it. Every edit is translated back into that shadow, and the buffer
is re-rendered from it, so the shadow is always the truth.

Undo is kept here too. The logical text no longer sits in a buffer of its own,
so Sublime's history would only be able to undo the rendering steps; this module
keeps its own stack of logical changes instead: one step per keystroke, or per
word when the rtl_undo_by setting says so.

The file on disk never sees the display form: on_pre_save swaps the real text in
first, and on_pre_close restores it so a restored session never comes back
holding presentation forms.
"""

import os
import re
import unicodedata
import zlib

import sublime
import sublime_plugin

from .lib.rtl_shaper import (RTL_SCAN_LIMIT, apply_visual_buffer_edit,
                             base_level, buffer_logical_caret, buffer_visual_caret,
                             has_rtl, row_at, row_edge, step_visual, to_logical,
                             to_visual, to_visual_text,
                             visual_span_logical_indices,
                             visual_span_to_logical)
from .lib.rtl_rows import merge
from .rtl_layout import Aligner

# marks a view that is currently rendered; also lets a reload find it again
INPLACE_FLAG = "rtl_inplace"

# the real text, parked on the view so a plugin reload can recover it
SHADOW_SETTING = "rtl_shadow"

# checksum of the rendering on screen, to tell a restored one from other text
RENDERED_SETTING = "rtl_rendered"

AUTO_SETTING = "rtl_auto_render"
# set while this module names an unsaved tab in place of Sublime
NAMING_SETTING = "rtl_names_tab"
ALIGN_SETTING = "rtl_align_right"
UNDO_SETTING = "rtl_undo_by"
FONT_SETTINGS = (("font_face", "rtl_font_face"),
                 ("font_options", "rtl_font_options"))
MAX_SIZE_SETTING = "rtl_max_file_size"

STATUS_KEY = "rtl_mode"
STATUS_TEXT = "RTL view"

SETTINGS_FILE = "ArabicRTL.sublime-settings"

DEFAULT_MAX_BUFFER = 1024 * 1024
UNDO_LIMIT = 10000
WATCH_MS = 400

HISTORY_COMMANDS = ("undo", "redo", "redo_or_repeat",
                    "soft_undo", "soft_redo")
WORD_UNITS = ("words", "word_ends", "subwords", "subword_ends")

AUTO_DELAY_MS = 400

_states = {}        # view id -> _State
_auto_pending = {}  # view id -> latest scheduled auto-render check
_auto_declined = set()   # views the user turned off; never re-render those


class _State(object):
    """Everything known about one view being rendered."""

    def __init__(self, view, logical, caret):
        self.logical = logical
        self.caret = caret
        self.opened_with = logical      # to tell a pure toggle from a real edit
        self.rendered = ""              # the visual text we last wrote
        self.anchor = (0, 0)            # (visual offset, logical offset)
        # 'auto', or a Wrap that also knows where rows break. Always the one
        # self.rendered was made with: edits are carried back through it.
        self.wrap = 'auto'
        self.aligner = Aligner(view) if setting(view, ALIGN_SETTING, True) \
            and hasattr(view, "viewport_extent") else None
        self.touched = None             # stretch changed since spacers were set
        self.tab_name = None            # (as shown, real) of an unsaved tab
        self.writes = 0                 # how often the buffer was rewritten
        # [(offset, removed, inserted, caret before, caret after)], oldest
        # first. Changes, not snapshots: one per keystroke has to stay small.
        self.undo = []
        self.redo = []
        self.coalesce = False           # may the next insert join the last step
        # the text as it stands on disk, or None when that is already unknown
        # because the buffer had unsaved edits before rendering started
        self.saved_logical = None
        self.scratch_before = False


def _all_text(view):
    return view.substr(sublime.Region(0, view.size()))


def _head_text(view):
    """As much of the buffer as has_rtl will look at, and no more, so asking
    whether a file is right-to-left does not copy a megabyte to find out."""
    return view.substr(sublime.Region(0, min(view.size(), RTL_SCAN_LIMIT)))


def consider_auto(view):
    """Render this view if the setting asks for it and the text warrants it."""
    if view.id() in _states or view.id() in _auto_declined:
        return
    if view.settings().get("is_widget"):
        return                          # a find box must keep what was typed
    if not setting(view, AUTO_SETTING, False):
        return
    if view.size() <= _max_buffer(view) and has_rtl(_head_text(view)):
        turn_on(view)


def _schedule_auto(view):
    """Re-check after a pause. Text becomes right-to-left partway through
    typing it, so checking only when a file opens misses everything written
    rather than loaded."""
    view_id = view.id()
    serial = _auto_pending.get(view_id, 0) + 1
    _auto_pending[view_id] = serial

    def run():
        if _auto_pending.get(view_id) != serial:
            return                      # superseded by a later keystroke
        _auto_pending.pop(view_id, None)
        if view.is_valid():
            consider_auto(view)

    sublime.set_timeout(run, AUTO_DELAY_MS)


def setting(view, key, default=None):
    """A view setting wins, so a project or a syntax can override; otherwise
    the package's own settings file, which is where users configure this."""
    value = view.settings().get(key)
    if value is not None:
        return value
    return sublime.load_settings(SETTINGS_FILE).get(key, default)


def _max_buffer(view):
    return setting(view, MAX_SIZE_SETTING, DEFAULT_MAX_BUFFER)


def _note(view, message):
    view.set_status("rtl_inplace", "RTL: " + message)
    sublime.set_timeout(lambda: view.erase_status("rtl_inplace"), 4000)


def state_of(view):
    return _states.get(view.id())


def plugin_loaded():
    # A reload drops the state but leaves rendered buffers on screen. The
    # shadow was parked on the view for exactly this case.
    for window in sublime.windows():
        for view in window.views():
            if not view.settings().get(INPLACE_FLAG):
                consider_auto(view)
                continue
            shadow = view.settings().get(SHADOW_SETTING)
            # Adopt only a view that really is showing the rendering of that
            # shadow. A stale flag -- left behind by a close, or brought back
            # with a restored session -- would otherwise re-enable the mode
            # silently, and the first edit would then rewrite the buffer from
            # text that no longer matches what is in it.
            text = _all_text(view)
            # The checksum is the test: where lines wrapped depends on the
            # window, so rendering the shadow again need not give this text.
            if shadow is None or (
                    _checksum(text) != view.settings().get(RENDERED_SETTING)
                    and text != to_visual_text(shadow)):
                _clear_marks(view)
                consider_auto(view)
                continue
            state = _State(view, shadow, 0)
            state.rendered = text
            state.saved_logical = None if view.is_dirty() else shadow
            _states[view.id()] = state
            # say so straight away: the mode was previously invisible until
            # the first edit happened to render and set this
            _render(view, state)
    _watch()


def _checksum(text):
    return zlib.crc32(text.encode("utf-8", "replace"))


# lam forms, then alef forms, as neighbours in display order
_LAM_THEN_ALEF = re.compile("([\ufedd-\ufee0])(?=[\ufe81-\ufe84\ufe87\ufe88"
                            "\ufe8d\ufe8e])")


def _shown_name(name):
    """The rendering of a name, held left to right as it stands. In display
    order the common "al" puts lam before alef, which fonts would merge into
    the ligature for "la"; a zero-width non-joiner keeps them apart."""
    return ("\u202d" + _LAM_THEN_ALEF.sub("\\1\u200c", to_visual(name))
            + "\u202c")


def _name_tab(view, logical, for_file=False):
    """Name an unsaved tab after its first line, as Sublime itself does.

    The tab strip draws a name left to right without reordering, while Windows
    does reorder the window title. The rendering, marked "left to right as it
    stands" (LRO ... PDF), comes out right in both. A name about to be offered
    as a file name must be the real text instead: `for_file`.
    """
    settings = view.settings()
    if view.file_name():
        return
    if not settings.get(NAMING_SETTING):
        if (settings.get("set_unsaved_view_name") is False
                or not settings.get("set_unsaved_view_name_for_syntax")):
            return                      # Sublime would not name it either
        settings.set(NAMING_SETTING, True)
        settings.set("set_unsaved_view_name", False)
    if view.name() and view.name() != settings.get("auto_name"):
        return                          # named by someone on purpose
    # as in Sublime's own set_unsaved_view_name.py
    name = "".join(ch for ch in logical.split("\n", 1)[0][:50].strip()
                   if unicodedata.category(ch)[0] != "C")
    if has_rtl(name) and not for_file:
        real = name
        name = _shown_name(real)
        state = _states.get(view.id())
        if state is not None:
            state.tab_name = (name, real)
    if name != view.name():
        view.set_name(name)
    settings.set("auto_name", name)     # lets Sublime take over again later


def _fix_file_name(view, state):
    """Saving through the menu, or from the question asked when a tab is
    closed, never passes through a plugin first, so the file has just been
    given the tab's display name. Give it the real one."""
    if state.tab_name is None or not view.file_name():
        return
    shown, real = state.tab_name
    folder, base = os.path.split(view.file_name())
    state.tab_name = None
    if shown not in base:
        return
    path = os.path.join(folder, base.replace(shown, real))
    if os.path.exists(path):
        _note(view, "saved under its display name: %s exists" % real)
        return
    try:
        os.rename(view.file_name(), path)
    except OSError as error:
        _note(view, "could not correct the file name: %s" % error)
        return
    view.retarget(path)


def _clear_marks(view):
    if view.settings().get(NAMING_SETTING):
        view.settings().erase(NAMING_SETTING)
        view.settings().erase("set_unsaved_view_name")
    for key in (INPLACE_FLAG, SHADOW_SETTING, RENDERED_SETTING):
        view.settings().erase(key)
    for key, _ in FONT_SETTINGS:
        view.settings().erase(key)


_watching = [False]


def _watch():
    """Sublime has no event for a resized window or a changed font, so look
    now and then, for as long as anything is rendered."""
    if _watching[0] or not hasattr(sublime, "PhantomSet"):
        return
    _watching[0] = True

    def run():
        if not _states:
            _watching[0] = False
            return
        for view in [w.active_view_in_group(g) for w in sublime.windows()
                     for g in range(w.num_groups())]:
            _refresh(view)
        sublime.set_timeout(run, WATCH_MS)

    sublime.set_timeout(run, WATCH_MS)


def _refresh(view):
    state = _states.get(view.id()) if view is not None else None
    if state is None or state.aligner is None or not state.aligner.stale():
        return
    if _all_text(view) != state.rendered:
        return                          # an edit is pending; it renders too
    if any(not region.empty() for region in view.sel()):
        return                          # leave a selection alone
    _render(view, state, follow=False)


# --------------------------------------------------------------------------
# turning it on and off
# --------------------------------------------------------------------------

def turn_on(view):
    if view.id() in _states or view.settings().get("rtl_source_id"):
        return False                    # already on, or this is a split mirror
    if view.size() > _max_buffer(view):
        _note(view, "file too large to render")
        return False
    caret = view.sel()[0].b if len(view.sel()) else 0
    state = _State(view, _all_text(view), caret)
    state.scratch_before = view.is_scratch()
    # Rendering rewrites the buffer, which Sublime counts as an edit. Whether
    # the *file* has unsaved changes is a question about the shadow, so track
    # that here and report it ourselves.
    state.saved_logical = None if view.is_dirty() else state.logical
    _states[view.id()] = state
    view.settings().set(INPLACE_FLAG, True)
    for key, source in FONT_SETTINGS:
        value = setting(view, source)
        if value:
            view.settings().set(key, value)
    _render(view, state)
    _watch()
    return True


def _unwind(view, state):
    """Undo Sublime's own history back to the real text it started from.
    True when it got there."""
    idle = 0
    for _ in range(5000):
        before = _all_text(view)
        if before == state.logical:
            return True
        view.run_command("undo")
        idle = idle + 1 if _all_text(view) == before else 0
        if idle > 2:
            break
    return False


def _undo_before_rendering(view, state):
    """Our own steps are used up. What was typed before the view was rendered
    is still in Sublime's history, so step back out and undo there."""
    if state.logical != state.opened_with or not _unwind(view, state):
        _render(view, state)
        return False
    turn_off(view)
    view.run_command("undo")
    undone = _all_text(view) != state.logical
    _auto_declined.discard(view.id())
    if has_rtl(_head_text(view)):
        turn_on(view)
    return undone


def turn_off(view):
    state = _states.pop(view.id(), None)
    if state is None:
        return False
    # A deliberate toggle off outranks the auto setting; without this, the
    # next keystroke would turn it straight back on.
    _auto_declined.add(view.id())
    _name_tab(view, state.logical, for_file=True)
    _clear_marks(view)
    if state.aligner:
        state.aligner.clear()
    view.erase_status(STATUS_KEY)
    view.set_scratch(state.scratch_before)

    untouched = (state.logical == state.opened_with and not state.undo)
    if untouched:
        # Rendering was the only change this view has seen, so undoing it
        # restores the buffer *and* Sublime's saved/modified state. Replacing
        # the text instead would leave the file looking edited when nothing
        # about it changed.
        _unwind(view, state)
    if _all_text(view) != state.logical:
        # The undo above did nothing -- a view restored with a session has no
        # history to undo -- so put the real text back explicitly. Skipping
        # this leaves the buffer holding the rendering and the real text lost.
        view.run_command("rtl_inplace_replace", {"text": state.logical})
    if view.is_dirty() and state.logical == state.saved_logical \
            and view.file_name():
        view.run_command("revert")      # same text; clears the unsaved mark
    view.sel().clear()
    view.sel().add(sublime.Region(min(state.caret, view.size())))
    view.show(view.sel()[0].b)
    return True


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------

def _diff_sizes(old, new):
    at, removed, inserted = _diff(old, new)
    return at, len(removed), len(inserted)


def _write(view, state, text):
    old = _all_text(view)
    if old != state.rendered:           # typed since the last render
        state.touched = merge(state.touched, _diff_sizes(state.rendered, old))
    if old != text:
        state.touched = merge(state.touched, _diff_sizes(old, text))
        view.run_command("rtl_inplace_replace", {"text": text})
        state.writes += 1
    state.rendered = text


def _render(view, state, follow=True):
    aligner = state.aligner
    for _ in range(3):
        state.wrap = aligner.wrap() if aligner else 'auto'
        _write(view, state, to_visual_text(state.logical, state.wrap))
        # glyphs met for the first time can only be measured once on screen,
        # and knowing their width may move the wrap points
        if not aligner or not aligner.measure(state.rendered):
            break
    if aligner:
        aligner.place(state.logical, state.wrap, state.touched)
        state.touched = None
    _name_tab(view, state.logical)
    view.settings().set(SHADOW_SETTING, state.logical)
    view.settings().set(RENDERED_SETTING, _checksum(state.rendered))
    view.set_status(STATUS_KEY, STATUS_TEXT)
    _update_dirty(view, state)
    _place_caret(view, state, follow)


def _update_dirty(view, state):
    """Show the file as modified only when the real text differs from disk.

    Scratch suppresses Sublime's own flag, which here would only be reporting
    that the buffer holds a rendering. It is switched back off the moment there
    are genuine unsaved changes, so closing still prompts for them.
    """
    saved = state.saved_logical
    view.set_scratch(saved is not None and state.logical == saved)


def _place_caret(view, state, follow=True):
    target = buffer_visual_caret(state.logical, state.caret, state.wrap)
    target = min(target, view.size())
    view.sel().clear()
    view.sel().add(sublime.Region(target))
    if follow:
        view.show(target)
    state.anchor = (target, state.caret)


def _caret_now(view, state):
    """The caret's logical offset: exact when it is where we put it."""
    if not len(view.sel()):
        return state.caret
    point = view.sel()[0].b
    if state.anchor[0] == point:
        return state.anchor[1]
    return buffer_logical_caret(state.logical, point, state.wrap)


# --------------------------------------------------------------------------
# history
# --------------------------------------------------------------------------

def _change(view, state, logical, caret, typing=False):
    """Make the real text `logical`, as one step that undo can take back."""
    caret = max(0, min(caret, len(logical)))
    at, removed, inserted = _diff(state.logical, logical)
    joins = (typing and state.coalesce and state.undo and not removed
             and setting(view, UNDO_SETTING, "character") == "word")
    if joins:
        start, gone, before, origin, _ = state.undo[-1]
        joins = start + len(before) == at
    if joins:
        state.undo[-1] = (start, gone, before + inserted, origin, caret)
    elif removed or inserted:
        state.undo.append((at, removed, inserted, state.caret, caret))
        if len(state.undo) > UNDO_LIMIT:
            del state.undo[0]
    state.redo = []
    state.coalesce = typing
    _apply(view, state, logical, caret)


def _apply(view, state, logical, caret):
    state.logical = logical
    state.caret = max(0, min(caret, len(logical)))
    _render(view, state)


def _undo(view, state):
    if not state.undo:
        if not _undo_before_rendering(view, state):
            _note(view, "nothing to undo")
        return
    step = state.undo.pop()
    state.redo.append(step)
    at, removed, inserted, before, _ = step
    state.coalesce = False
    text = state.logical
    _apply(view, state, text[:at] + removed + text[at + len(inserted):],
           before)


def _redo(view, state):
    if not state.redo:
        _note(view, "nothing to redo")
        return
    step = state.redo.pop()
    state.undo.append(step)
    at, removed, inserted, _, after = step
    state.coalesce = False
    text = state.logical
    _apply(view, state, text[:at] + inserted + text[at + len(removed):],
           after)


# --------------------------------------------------------------------------
# edits made in the rendered buffer
# --------------------------------------------------------------------------

def _common(limit, same):
    """Largest n up to limit for which same(n) holds, by bisection: comparing
    slices is far quicker than comparing characters one by one."""
    low, high = 0, limit
    while low < high:
        middle = (low + high + 1) // 2
        if same(middle):
            low = middle
        else:
            high = middle - 1
    return low


def _diff(old, new):
    """-> (offset, removed, inserted), the one change from old to new."""
    limit = min(len(old), len(new))
    prefix = _common(limit, lambda n: old[:n] == new[:n])
    suffix = _common(limit - prefix,
                     lambda n: old[len(old) - n:] == new[len(new) - n:])
    return (prefix, old[prefix:len(old) - suffix],
            new[prefix:len(new) - suffix])


def handle_edit(view):
    state = _states.get(view.id())
    if state is None:
        return
    new_visual = _all_text(view)
    if new_visual == state.rendered:
        return                          # our own write

    if len(view.sel()) > 1:
        _note(view, "multiple cursors are not supported here")
        _render(view, state)
        return

    old_visual = state.rendered
    typed = _typed_at_caret(state, old_visual, new_visual)
    if typed is not None:
        logical, caret, inserted = typed
        # A run of ordinary typing is one undo step, but whitespace ends the
        # run, so undo steps back a word at a time rather than unwinding
        # everything typed since the view was opened.
        run_on = not any(ch.isspace() for ch in inserted)
    else:
        prefix, removed, inserted = _diff(old_visual, new_visual)
        logical, caret = apply_visual_buffer_edit(
            state.logical, old_visual, prefix, removed, inserted, state.wrap)
        run_on = False

    if logical is None:
        _note(view, "could not translate that edit")
        _render(view, state)
        return

    _change(view, state, logical, caret, typing=run_on)


def _typed_at_caret(state, old_visual, new_visual):
    """Plain typing at the caret we placed -> (logical, caret, typed), else None.

    Where a left-to-right run meets a right-to-left one, one visual offset
    stands for two logical ones. The caret's own logical offset settles it, so
    a typed word does not scatter across the boundary.
    """
    at_visual, at_logical = state.anchor
    grew = len(new_visual) - len(old_visual)
    if grew <= 0 or at_logical > len(state.logical):
        return None
    if (new_visual[:at_visual] != old_visual[:at_visual]
            or new_visual[at_visual + grew:] != old_visual[at_visual:]):
        return None
    logical = to_logical(new_visual[at_visual:at_visual + grew])
    return (state.logical[:at_logical] + logical + state.logical[at_logical:],
            at_logical + len(logical), logical)


# --------------------------------------------------------------------------
# caret-relative operations, done on the text rather than the screen
# --------------------------------------------------------------------------

def _kind(ch, separators):
    if ch.isspace():
        return 'space'
    if ch in separators:
        return 'punct'
    return 'word'


def _word_edge(text, pos, forward, separators):
    """The word boundary Sublime would land on, computed on logical text."""
    n = len(text)
    i = pos
    if forward:
        while i < n and _kind(text[i], separators) == 'space':
            i += 1
        if i < n:
            kind = _kind(text[i], separators)
            while i < n and _kind(text[i], separators) == kind:
                i += 1
    else:
        while i > 0 and _kind(text[i - 1], separators) == 'space':
            i -= 1
        if i > 0:
            kind = _kind(text[i - 1], separators)
            while i > 0 and _kind(text[i - 1], separators) == kind:
                i -= 1
    return i


def _separators(view):
    return view.settings().get("word_separators") or ""


def delete(view, state, forward, by_word):
    point = _caret_now(view, state)
    if by_word:
        edge = _word_edge(state.logical, point, forward, _separators(view))
    else:
        edge = point + (1 if forward else -1)
    start, end = (point, edge) if forward else (edge, point)
    start = max(0, start)
    end = min(len(state.logical), end)
    if start >= end:
        return
    _change(view, state, state.logical[:start] + state.logical[end:], start)


def _line_at(text, point):
    start = text.rfind('\n', 0, point) + 1
    end = text.find('\n', point)
    return start, text[start:len(text) if end < 0 else end]


def move(view, state, right, by_word, origin):
    """The caret goes the way the arrow key points, as in any other editor:
    right-to-left text is read towards the left, so there the left arrow is
    the one that moves on through the text."""
    line_start, line = _line_at(state.logical, origin)
    forward = right != (base_level(line) == 1)
    if by_word:
        target = _word_edge(state.logical, origin, forward, _separators(view))
        state.caret = max(0, min(target, len(state.logical)))
        state.coalesce = False
        _place_caret(view, state)
        return
    column = _visual_column(state)
    visual_start = state.anchor[0] - column
    # The caret is put exactly where the step went and not worked out again
    # from the logical offset: at a change of direction that is drawn in two
    # places, and jumping to the other one would skip or repeat letters.
    spot = step_visual(line, column, right, state.wrap)
    if spot is None:                    # at the edge: on to another row
        row, count = row_at(line, column, state.wrap)
        step = 1 if forward else -1
        if 0 <= row + step < count:
            spot = row_edge(line, row + step, forward, state.wrap)
        elif forward and line_start + len(line) < len(state.logical):
            visual_start += len(to_visual(line, state.wrap)) + 1
            line_start, line = _line_at(state.logical,
                                        line_start + len(line) + 1)
            spot = row_edge(line, 0, True, state.wrap)
        elif not forward and line_start > 0:
            line_start, line = _line_at(state.logical, line_start - 1)
            visual_start -= len(to_visual(line, state.wrap)) + 1
            spot = row_edge(line, -1, False, state.wrap)
        else:
            spot = column, origin - line_start
    state.caret = line_start + spot[1]
    state.anchor = (visual_start + spot[0], state.caret)
    state.coalesce = False
    _show_caret(view, state.anchor[0])


def _visual_column(state):
    point = state.anchor[0]
    return point - (state.rendered.rfind('\n', 0, point) + 1)


def _show_caret(view, point):
    view.sel().clear()
    view.sel().add(sublime.Region(point))
    view.show(point)


def cut_span(view, state, vis_start, vis_end):
    """Remove what a visual selection covers, in logical terms."""
    doomed = set(visual_span_logical_indices(
        state.logical, vis_start, vis_end, state.wrap))
    if not doomed:
        return
    kept = "".join(ch for i, ch in enumerate(state.logical) if i not in doomed)
    _change(view, state, kept, min(doomed))


def move_to(view, state, to, origin, start=None):
    point = origin
    if to == "bol" or to == "hardbol":
        target = state.logical.rfind('\n', 0, point) + 1
    elif to == "eol" or to == "hardeol":
        nxt = state.logical.find('\n', point)
        target = len(state.logical) if nxt < 0 else nxt
    elif to == "bof":
        target = 0
    elif to == "eof":
        target = len(state.logical)
    else:
        return False
    if start is not None:
        point = buffer_visual_caret(state.logical, target, state.wrap)
        view.sel().clear()
        view.sel().add(sublime.Region(start, point))
        view.show(point)
        return True
    state.caret = target
    _place_caret(view, state)
    return True


def _follow_caret(view):
    state = _states.get(view.id())
    if state is None or not len(view.sel()):
        return
    if _all_text(view) != state.rendered:
        return                          # an edit is pending; its caret wins
    point = view.sel()[0].b
    if point == state.anchor[0]:
        return                          # exactly where we put it
    state.caret = buffer_logical_caret(state.logical, point, state.wrap)
    state.anchor = (point, state.caret)
    state.coalesce = False              # a caret jump ends the typing run


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

class RtlInplaceReplaceCommand(sublime_plugin.TextCommand):
    """Internal: the only writer this module has. Touches only what differs,
    which keeps the scroll position and the other lines' spacers in place."""

    def run(self, edit, text):
        at, removed, inserted = _diff(_all_text(self.view), text)
        self.view.replace(edit, sublime.Region(at, at + len(removed)),
                          inserted)


class RtlHistoryCommand(sublime_plugin.TextCommand):
    """Undo or redo in the real text."""

    def run(self, edit, forward=False):
        view = self.view

        def step():
            handle_edit(view)           # a key still on its way in goes first
            state = _states.get(view.id())
            if state is not None:
                (_redo if forward else _undo)(view, state)

        sublime.set_timeout(step, 0)


class RtlSaveUnsavedCommand(sublime_plugin.TextCommand):
    """Save a tab that has no file yet, offering its real text as the name."""

    def run(self, edit):
        view = self.view

        def save():
            handle_edit(view)
            state = _states.get(view.id())
            if state is not None:
                _name_tab(view, state.logical, for_file=True)
            view.run_command("prompt_save_as")

        sublime.set_timeout(save, 0)


class RtlToggleCommand(sublime_plugin.TextCommand):
    """Render this file in place, or put it back."""

    def run(self, edit):
        # Afterwards, not now: Sublime cannot undo or revert from inside a
        # command, and turning off needs that to leave the file unmodified.
        view = self.view
        sublime.set_timeout(lambda: turn_off(view) or turn_on(view), 0)

    def is_checked(self):
        return self.view.id() in _states

    def is_enabled(self):
        return self.view.settings().get("rtl_source_id") is None


class RtlToggleContextCommand(RtlToggleCommand):
    """The same toggle, for the tab's right-click menu only.

    That menu is shared with every other installed package, so this earns its
    place there only on a file the command would actually do something to. The
    command palette and the View menu keep the unconditional rtl_toggle, which
    is where someone looks for a feature they have not found yet -- and where
    they can still force it on a file whose right-to-left text sits past the
    stretch has_rtl reads.
    """

    def is_visible(self):
        # already rendered, so turning it back off is offered in the same place
        return self.view.id() in _states or has_rtl(_head_text(self.view))


class RtlInplaceListener(sublime_plugin.EventListener):

    def on_load(self, view):
        consider_auto(view)

    def on_activated(self, view):
        consider_auto(view)
        state = _states.get(view.id())
        if state is not None:
            _name_tab(view, state.logical)      # a save may have been cancelled
        _refresh(view)

    def on_reload(self, view):
        self._reread(view)

    def on_revert(self, view):
        self._reread(view)

    def _reread(self, view):
        """Another program changed the file and Sublime loaded it again: the
        buffer holds real text now, and that is what counts."""
        state = _states.get(view.id())
        if state is None:
            return
        state.logical = state.rendered = _all_text(view)
        state.saved_logical = state.opened_with = state.logical
        state.undo, state.redo, state.writes = [], [], 0
        _apply(view, state, state.logical, state.caret)

    def on_window_command(self, window, name, args):
        if name in ("save", "save_all", "prompt_save_as"):
            for view in window.views():
                handle_edit(view)       # do not leave the last key behind

    def on_modified(self, view):
        if view.id() in _states:
            sublime.set_timeout(lambda: handle_edit(view), 0)
        else:
            # the text may have only just become right-to-left
            point = view.sel()[0].b if len(view.sel()) else 0
            if point and has_rtl(view.substr(
                    sublime.Region(point - 1, point))):
                sublime.set_timeout(
                    lambda: view.is_valid() and consider_auto(view), 0)
            else:
                _schedule_auto(view)

    def on_text_command(self, view, name, args):
        state = _states.get(view.id())
        if state is None:
            return None
        args = args or {}

        if name == "save":
            handle_edit(view)           # do not leave the last key behind

        if name in HISTORY_COMMANDS:
            forward = name in ("redo", "redo_or_repeat", "soft_redo")
            sublime.set_timeout(
                lambda: (_redo if forward else _undo)(view, state), 0)
            return ("rtl_inplace_noop", {})

        # Copy and cut must put the real characters on the clipboard. Left
        # alone they would copy the rendering, which is a display-only
        # encoding -- it would look right when pasted back here and be wrong
        # everywhere else.
        if name in ("copy", "cut"):
            picked = [r for r in view.sel() if not r.empty()]
            if len(picked) == 1:
                start, end = sorted((picked[0].a, picked[0].b))
                sublime.set_clipboard(
                    visual_span_to_logical(state.logical, start, end,
                                           state.wrap))
                if name == "cut":
                    sublime.set_timeout(
                        lambda: cut_span(view, state, start, end), 0)
                return ("rtl_inplace_noop", {})

        if name in ("left_delete", "right_delete") and _single_caret(view):
            forward = name == "right_delete"
            sublime.set_timeout(
                lambda: delete(view, state, forward, False), 0)
            return ("rtl_inplace_noop", {})

        if name == "delete_word" and _single_caret(view):
            forward = bool(args.get("forward"))
            sublime.set_timeout(lambda: delete(view, state, forward, True), 0)
            return ("rtl_inplace_noop", {})

        return None

    def on_post_text_command(self, view, name, args):
        """Caret movement is corrected after the fact, never replaced.

        Replacing the move command stops Sublime moving the caret, and if the
        replacement then fails to run the key does nothing at all. Letting the
        move happen and adjusting it afterwards means the caret has always
        moved, whatever else goes wrong.
        """
        state = _states.get(view.id())
        if state is None:
            return
        args = args or {}
        origin = state.anchor[1]        # where the caret was before the move
        if name == "move" and not args.get("extend"):
            by = args.get("by")
            if by == "characters" or by in WORD_UNITS:
                move(view, state, bool(args.get("forward")),
                     by in WORD_UNITS, origin)
        elif name == "move_to" and len(view.sel()) == 1:
            if args.get("to") in ("bol", "eol", "hardbol", "hardeol",
                                  "bof", "eof"):
                start = view.sel()[0].a if args.get("extend") else None
                move_to(view, state, args.get("to"), origin, start)

    def on_selection_modified(self, view):
        """Follow the caret when it is moved by a click or anything else.

        Deferred so it runs after on_post_text_command, which has already put
        the caret where it belongs and refreshed the anchor; this then sees a
        matching anchor and does nothing.
        """
        if view.id() in _states:
            sublime.set_timeout(lambda: _follow_caret(view), 0)

    def on_pre_save(self, view):
        state = _states.get(view.id())
        if state is None:
            return
        # Sublime's own trimming and final line break were worked out on the
        # rendering, where the end of a line is on the other side. Do both on
        # the real text instead.
        tidy = _tidied(view, state)
        if tidy != state.logical:
            at, removed, inserted = _diff(state.logical, tidy)
            caret = min(state.caret, len(tidy))
            if state.caret > at:
                caret = min(caret, max(at, state.caret - len(removed)))
            state.undo.append((at, removed, inserted, state.caret, caret))
            state.redo = []
            state.logical, state.caret = tidy, caret
        # what reaches disk is the real text, never the display form
        _write(view, state, state.logical)

    def on_post_save(self, view):
        state = _states.get(view.id())
        if state is not None:
            # Sublime may have trimmed trailing spaces or added a last line
            # break on the way out. The buffer is what was written, so it is
            # the real text now.
            written = _all_text(view)
            if written != state.logical and state.rendered == state.logical:
                at, removed, inserted = _diff(state.logical, written)
                state.undo.append((at, removed, inserted, state.caret,
                                   min(state.caret, len(written))))
                state.logical = written
                state.caret = min(state.caret, len(written))
            state.opened_with = state.logical
            state.saved_logical = state.logical      # now level with disk
            _fix_file_name(view, state)
            if view.settings().get(NAMING_SETTING):
                view.settings().erase(NAMING_SETTING)
                view.settings().erase("set_unsaved_view_name")
            _render(view, state)

    def on_pre_close(self, view):
        # a restored session must not come back holding presentation forms
        # Unconditionally: a rendered view is marked scratch whenever its text
        # matches disk, so testing that here would skip the restore on exactly
        # the clean files this is meant to protect.
        state = _states.get(view.id())
        if state is not None:
            view.run_command("rtl_inplace_replace", {"text": state.logical})
        # clear the marks too, or a restored session comes back with the mode
        # turned on for a file the user never toggled
        _clear_marks(view)
        _states.pop(view.id(), None)
        _auto_pending.pop(view.id(), None)
        _auto_declined.discard(view.id())


def _tidied(view, state):
    """The real text as Sublime's save settings want it written."""
    settings = view.settings()
    text = state.logical
    trim = settings.get("trim_trailing_white_space_on_save")
    if trim and trim != "none":
        lines = text.split('\n')
        kept = set()
        if settings.get("trim_only_modified_white_space"):
            kept.update((state.saved_logical or state.opened_with).split('\n'))
        spared = (text.count('\n', 0, state.caret)
                  if trim == "not_on_caret" else -1)
        text = '\n'.join(
            line if line in kept or row == spared else line.rstrip(' \t')
            for row, line in enumerate(lines))
    if settings.get("ensure_newline_at_eof_on_save") and text \
            and not text.endswith('\n'):
        text += '\n'
    return text


class RtlInplaceNoopCommand(sublime_plugin.TextCommand):
    def run(self, edit):
        pass


def _single_caret(view):
    return len(view.sel()) == 1 and view.sel()[0].empty()
