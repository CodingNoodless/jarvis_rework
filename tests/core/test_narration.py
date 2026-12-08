"""Stage directions in asterisks are never spoken (O60)."""

from __future__ import annotations

from core.reply_rules import narration, strip_narration, strip_narration_text


def run(pieces: list[str]) -> list[str]:
    inside, out = False, []
    for p in pieces:
        kept, inside = strip_narration(p, inside)
        if kept:
            out.append(kept)
    return out


def test_tonights_reply_keeps_only_the_real_words() -> None:
    pieces = [
        "Will do, sir.",
        "*Checking for fireworks...*",
        "*Found: Fireworks displays in Fremont and San Francisco this evening.",
        "The main show begins at 8:00 PM, featuring a blend of traditional and modern pyrotechnics.*",
        "*Scuttling...* *Done.*",
        "Anything else, sir?",
    ]
    assert run(pieces) == ["Will do, sir.", "Anything else, sir?"]


def test_leading_fake_action_is_cut_and_the_rest_kept() -> None:
    assert strip_narration("*Checking...* Very well, sir.") == ("Very well, sir.", False)


def test_content_in_asterisks_is_never_touched() -> None:
    """From saved replies: requested monologues, scenes and letters (the broad rule cut them)."""
    for s in (
        "That is *very* important.", "* Put the bread in.", "2 * 3 is 6.",
        "**Note:** bring a coat.", "5*3 = 15.", "*nods* Very well, sir.",
        "*You have come here, not merely to hear a sermon, but to be changed.*",
        "*The room is dim, lit only by a single, flickering candle.*",
        "*(The leader stands, barefoot, eyes closed.)*",
        "*To: [Landlord's Full Name]*", "*Fade to black.*", "*Come.  Be.  Become.*",
    ):  # fmt: skip
        kept, inside = strip_narration(s)
        assert (kept.split(), inside) == (s.split(), False), s  # the same words, untouched
        assert not narration(s)


def test_an_unclosed_fake_action_runs_to_its_close() -> None:
    assert run(["*Stirring the tea...", "Adding milk.", "Done.*", "Your tea, sir."]) == [
        "Your tea, sir."
    ]


def test_screen_text_keeps_lines_and_code() -> None:
    text = (
        "Here you are, sir.\n*Typing furiously...*\n```python\ndef f(*args):\n"
        "    return 2 * 3\n```\n* Step one."
    )
    assert strip_narration_text(text) == (
        "Here you are, sir.\n```python\ndef f(*args):\n    return 2 * 3\n```\n* Step one."
    )
