"""Splits a streamed reply into speakable pieces for TTS.

The first piece is a clause, as early as possible: a sentence end, a clause boundary after at
least 3 words, or 6 words with no boundary yet (the rule the benchmarks timed as "first
clause"). After that, pieces are whole sentences (or lines), so the guard can check each
sentence before any of it is spoken (D53); sentences past 40 words split at a comma.

Markdown is cleaned for speech; fenced code is not read aloud (D51: the HUD will show it).
"""

from __future__ import annotations

import re

MIN_CLAUSE_WORDS = 3
MAX_WORDS_BEFORE_SPEAKING = 6
LONG_SENTENCE_WORDS = 40

_CLAUSE_END = re.compile(r"[.!?;:,—](\s|$)")
_SENTENCE_END = re.compile(r"[.!?](?=\s)|\n+")
_FENCE = "```"


def speakable(text: str) -> str:
    """Markdown and symbols stripped for TTS; empty if nothing is left to say."""
    t = re.sub(r"`([^`]*)`", r"\1", text)
    t = re.sub(r"^\s*(#{1,6}|[-*+]|\d+[.)])\s+", "", t, flags=re.M)
    t = re.sub(r"(\*\*|__|\*|_)(\S[^*_]*?)\1", r"\2", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t if re.search(r"\w", t) else ""


class Segmenter:
    """Feed text deltas; get complete pieces back in order."""

    def __init__(self) -> None:
        self._buf = ""
        self._first = True
        self._in_code = False

    def feed(self, delta: str) -> list[str]:
        self._buf += delta
        out: list[str] = []
        while (piece := self._next()) is not None:
            out.append(piece)
        return out

    def flush(self) -> list[str]:
        rest, self._buf = self._buf, ""
        if self._in_code:
            return []
        rest = rest.split(_FENCE)[0]
        return [rest.strip()] if rest.strip() else []

    def _next(self) -> str | None:
        fence = self._buf.find(_FENCE)
        if self._in_code:
            if fence < 0:
                return None
            self._buf = self._buf[fence + len(_FENCE) :]
            self._in_code = False
            return self._next()
        head = self._buf if fence < 0 else self._buf[:fence]
        cut = self._cut(head)
        if cut is None:
            if fence < 0:
                return None
            # code starts: whatever precedes it is a piece
            piece, self._buf = head.strip(), self._buf[fence + len(_FENCE) :]
            self._in_code = True
            if piece:
                self._first = False
                return piece
            return self._next()
        piece, self._buf = head[:cut].strip(), self._buf[cut:]
        if not piece:
            return self._next()
        self._first = False
        return piece

    def _cut(self, text: str) -> int | None:
        """Where the next piece ends in `text`, or None if it isn't complete yet."""
        if self._first:
            for words, m in enumerate(re.finditer(r"\S+", text), start=1):
                tail = text[m.end() : m.end() + 1]
                ends_clause = _CLAUSE_END.match(text, m.end() - 1) is not None and tail != ""
                ends_sentence = m.group()[-1] in ".!?" and tail != ""
                if ends_sentence or (words >= MIN_CLAUSE_WORDS and ends_clause):
                    return m.end()
                if words >= MAX_WORDS_BEFORE_SPEAKING and tail != "":
                    return m.end()
            return None
        m = _SENTENCE_END.search(text)
        if m:
            return m.end()
        words = list(re.finditer(r"\S+", text))
        if len(words) > LONG_SENTENCE_WORDS:
            for w in words[LONG_SENTENCE_WORDS:]:
                if w.group().endswith(",") and text[w.end() : w.end() + 1]:
                    return w.end()
        return None
