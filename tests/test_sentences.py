"""Automatic checks for voicebot/sentences.py (the sentence splitter)."""

import pytest

from voicebot.sentences import SentenceSplitter


def split(text: str, piece_size: int) -> list[str]:
    """Feed text in pieces of piece_size characters, like a stream from the LLM."""
    splitter = SentenceSplitter()
    sentences = []
    for i in range(0, len(text), piece_size):
        sentences += splitter.feed(text[i : i + piece_size])
    if (rest := splitter.flush()) is not None:
        sentences.append(rest)
    return sentences


CASES = [
    ("Hello there. How are you?", ["Hello there.", "How are you?"]),
    ("Sure! Which day works? Monday is open.", ["Sure!", "Which day works?", "Monday is open."]),
    ("You'll see Dr. Wong at 9 a.m. on Monday.", ["You'll see Dr. Wong at 9 a.m. on Monday."]),
    ("It's 3.5 miles away. Drive safely.", ["It's 3.5 miles away.", "Drive safely."]),
    ('She said "thanks." Then she left.', ['She said "thanks."', "Then she left."]),
    ("Wait... really? Yes.", ["Wait...", "really?", "Yes."]),
    ("First line\nSecond line", ["First line", "Second line"]),
    ("No full stop at the end", ["No full stop at the end"]),
]


@pytest.mark.parametrize("text, expected", CASES)
@pytest.mark.parametrize("piece_size", [1, 3, 1000])  # one character at a time, small pieces, all at once
def test_split(text, expected, piece_size):
    assert split(text, piece_size) == expected


def test_sentence_is_handed_over_as_soon_as_it_is_complete():
    splitter = SentenceSplitter()
    assert splitter.feed("Hello there") == []
    assert splitter.feed(".") == []                   # not sure yet: could be "there.com"
    assert splitter.feed(" How") == ["Hello there."]  # the space proves the sentence ended
    assert splitter.flush() == "How"
