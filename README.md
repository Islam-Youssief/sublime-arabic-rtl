# Arabic (RTL) support for Sublime Text 4

Type and edit Arabic in Sublime Text: letters joined, right to left, aligned to
the right. The file on disk always keeps ordinary Arabic characters.

![Arabic text joined and right-aligned in Sublime Text](docs/screenshot.png)

Sublime Text has [no right-to-left support](https://github.com/sublimehq/sublime_text/issues/109):
it draws Arabic reversed. This package shows a joined, reordered rendering in
the same tab, and translates every edit back to the real text.

Developed and tested on **Windows with Sublime Text 4 (build 4200)**. macOS and
Linux are untested.

## Install

Download or clone this repository, then run in its folder:

    powershell -ExecutionPolicy Bypass -File install.ps1

No Package Control and no internet needed. Restart Sublime Text afterwards.
Run it again to update, or with `-Uninstall` to remove. For a portable copy of
Sublime Text, add `-DataDir <path to its Data folder>`.

By hand: copy the `ArabicRTL` folder into the folder that *Preferences > Browse
Packages* opens. Keep the folder name.

## Use

Tabs containing Arabic switch over by themselves.

| Keys | Action |
| --- | --- |
| **Right Ctrl + Right Shift** (press and let go) | Turn the Arabic view on or off for this tab |
| Left / Right arrows | Move the way they point |
| Ctrl+Z / Ctrl+Y | Undo / redo, one character at a time |

The toggle is also under *View > RTL View* and in the Command Palette. To use
another key, bind the `rtl_toggle` command.

## Settings

*Preferences > Package Settings > ArabicRTL > Settings*

| Setting | Default | Meaning |
| --- | --- | --- |
| `rtl_auto_render` | `true` | Switch automatically when a tab contains Arabic |
| `rtl_align_right` | `true` | Put right-to-left lines at the right edge |
| `rtl_toggle_right_ctrl_shift` | `true` | The Right Ctrl + Right Shift toggle |
| `rtl_undo_by` | `"character"` | Or `"word"` |
| `rtl_font_face` | `"Tahoma"` | Font for Arabic tabs only. Also suitable: Arial, Sakkal Majalla, Courier New (monospaced) |
| `rtl_font_options` | `["gdi"]` | Sublime's default drawing mode puts Arabic letters beside the caret |
| `rtl_max_file_size` | `1048576` | Larger files, in characters, are left alone |

## Known limitations

- **Search does not find Arabic while the Arabic view is on.** Find, Replace and
  Find in Files on an open tab see the rendering, not the real text. Turn the
  view off with Right Ctrl + Right Shift, search, then turn it on again.
- **One cursor only.** Edits with several cursors are refused in the Arabic view.
- **Direction follows the first letter of a line.** A line starting with an
  English word stays on the left, even with Arabic after it.
- **Arabic file names look reversed in the tab** once a file is saved. Sublime
  draws the tab from the file name itself. Unsaved tabs are shown correctly.
- **Saving an unsaved tab from the menu or the close question** offers a file
  name in display form. The package renames the file to the real name right
  after saving. Ctrl+S offers the real name straight away.
- **Very long documents** (over 4000 right-to-left rows) are not right-aligned.
- **The font must contain joined Arabic letters** (Unicode presentation forms).
  Many programming fonts do not, and show boxes.
- **Letters without presentation forms** in Unicode, as in some Kurdish, Pashto
  and Jawi, stay unjoined.
- **If Windows uses Ctrl+Shift to switch keyboards**, Right Ctrl + Right Shift
  does both. Change either one.

## Privacy

Sublime keymaps cannot bind modifier keys alone. While Sublime is in front, the
package asks Windows whether Right Ctrl and Right Shift are down, and whether
another key is down with them. It installs no keyboard hook and stores or sends
nothing. Set `rtl_toggle_right_ctrl_shift` to `false` to stop it.

## Tests

    python -X utf8 tests/run.py

## License

[MIT](LICENSE)
