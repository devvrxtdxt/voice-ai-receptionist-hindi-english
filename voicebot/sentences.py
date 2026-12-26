"""
Cut a stream of LLM text pieces into whole sentences for the mouth.

The brain sends text in small pieces: "Your", " appoint", "ment is", ...
The mouth needs whole sentences to sound natural. So we collect pieces and hand
over each sentence the moment it's complete. The mouth can start speaking the
first sentence while the brain is still writing the second (Stage 3's lesson:
the caller waits only for the FIRST sentence).

Where does a sentence end? Not at every full stop:
  "Dr. Wong"   - a full stop after a title is not an end
  "3.5 miles"  - a full stop between digits is not an end
  "Hello."     - we can't be sure until the next character arrives, so a sentence
                 only ends when punctuation is followed by a space or new line.
"""

import re

# Words that end with a full stop without ending the sentence (lowercase, no final dot).
ABBREVIATIONS = {"dr", "mr", "mrs", "ms", "prof", "st", "a.m", "p.m", "e.g", "i.e", "etc", "vs", "no"}

# . ! or ? (maybe several, maybe followed by a closing quote or bracket), then a space
# or new line. Or a new line on its own.
_SENTENCE_END = re.compile(r"[.!?]+[\"')\]]*(?=\s)|\n")


class SentenceSplitter:
    def __init__(self) -> None:
        self.buffer = ""

    def feed(self, piece: str) -> list[str]:
        """Add a piece of text. Returns any sentences that are now complete."""
        self.buffer += piece
        sentences = []
        while (end := self._find_end()) is not None:
            sentence = self.buffer[:end].strip()
            self.buffer = self.buffer[end:].lstrip()
            if sentence:
                sentences.append(sentence)
        return sentences

    def flush(self) -> str | None:
        """The reply is finished: hand over whatever is left."""
        rest, self.buffer = self.buffer.strip(), ""
        return rest or None

    def _find_end(self) -> int | None:
        for match in _SENTENCE_END.finditer(self.buffer):
            if match.group().startswith(".") and self._word_before(match.start()) in ABBREVIATIONS:
                continue  # "Dr. Wong": keep going
            return match.end()
        return None

    def _word_before(self, position: int) -> str:
        """The word just before a full stop, lowercased: "...with Dr" -> "dr"."""
        found = re.search(r"([A-Za-z.]+)$", self.buffer[:position])
        return found.group(1).lower().rstrip(".") if found else ""
