"""Consultant briefs: names stripped, numbers kept (D58)."""

from __future__ import annotations

from core.brief import dose_brief, render, scrub, split_names


def test_names_go_numbers_stay() -> None:
    s = scrub("Hey Jarvis, my wife Priya weighs 55 kg. How much ibuprofen can she take?")
    assert s.text == "My wife weighs 55 kg. How much ibuprofen can she take?"
    assert s.removed == 2


def test_configured_names_contacts_and_addresses() -> None:
    s = scrub(
        "Rohit had 4 beers in 3 hours at 70 kg, call +44 7700 900123 or r@example.com "
        "from 12 Baker Street",
        names=["Rohit"],
    )
    assert "Rohit" not in s.text
    assert "7700" not in s.text
    assert "example.com" not in s.text
    assert "Baker" not in s.text
    for keep in ("4 beers", "3 hours", "70 kg"):
        assert keep in s.text


def test_self_name_and_relation_with_comma() -> None:
    assert scrub("I'm Sam and I weigh 80 kg").text == "I'm [name] and I weigh 80 kg"
    s = scrub("How much paracetamol can my son, Arjun take? He is 8 and 25 kg.")
    assert s.text == "How much paracetamol can my son take? He is 8 and 25 kg."


def test_plain_numbers_are_not_phone_numbers() -> None:
    assert scrub("Is 1,200 mg in 24 hours too much at 70 kg?").removed == 0


def test_brief_has_scrubbed_context_and_no_personal_data() -> None:
    p = dose_brief(
        "And how many can Rohit have?",
        earlier_user=["old", "I weigh 70 kg", "My friend Dev had two pints"],
        last_reply="Sir, two pints is about 4.5 units.",
        names=split_names(" Rohit , "),
        max_cost_usd=0.25,
    )
    text = render(p.brief)
    assert "Rohit" not in text
    assert "Dev" not in text
    assert "old" not in text
    assert "70 kg" in text
    assert "two pints" in text
    assert "4.5 units" in text
    assert not p.brief.allow_personal_data
    assert p.removed == 2
