"""Recognises two modifier keys pressed together and let go, nothing else.

Plain Python, so it can be checked outside the editor.
"""


class Chord(object):
    def __init__(self):
        self._armed = False     # both have been down together
        self._spoiled = False   # another key joined in: it is a shortcut

    def feed(self, first, second, others):
        """Report which keys are down now; `others` is asked only when needed.
        True once per clean press, when a key of the pair is let go."""
        if first and second:
            self._armed = True
            self._spoiled = self._spoiled or others()
            return False
        fired = self._armed and not self._spoiled
        self._armed = False
        if not first and not second:
            self._spoiled = False
        elif fired:
            self._spoiled = True    # wait for the other one to come up too
        return fired
