# Stage 3: The mouth (text-to-speech)

**Goal:** turn the bot's replies into natural speech, start talking as fast as possible,
and make sure text written for screens sounds right out loud.

**What I built**
- `voicebot/tts.py`: the "mouth", a `TextToSpeech` class wrapping Piper
- `voicebot/speech_text.py`: `prepare_for_speech()`, which cleans text before it's spoken
- `voicebot/audio.py` gained `play()`, `play_stream()` and `resample()`
- `tests/test_speech_text.py`: 19 automatic checks for the cleanup rules
- `labs/03_mouth/`:
  - `say.py`: speaks any text and shows the phonemes and timings
  - `stream_vs_wait.py`: waiting for the whole reply vs speaking sentence by sentence
  - `round_trip.py`: the mouth speaks tricky sentences and the ears check what they heard

---

## 1. How Piper speaks

1. **Text becomes phonemes.** espeak-ng, a pronunciation library inside Piper, turns
   spelling into speech sounds written in the International Phonetic Alphabet:
   "book" becomes `bˈʊk` (`ˈ` marks the stressed part). It also splits the text into
   sentences.
2. **Phonemes become audio.** A neural network (a VITS model, stored as a 60 MB `.onnx`
   file) turns each sentence's phonemes straight into audio samples.
3. **One sentence at a time.** `synthesize()` is a generator: it hands back each
   sentence's audio as soon as it's made.

**ONNX** is a standard file format for AI models. **onnxruntime** runs them on almost any
computer, which is why Piper works on Windows, Mac and Raspberry Pi.

**Voice:** `en_US-lessac-medium`, the same as the original project. It makes **22,050
samples per second**, while the ears use 16,000. Every part has its own sample rate, so
audio has to be **resampled** when it moves between them (`audio.resample()`), and
played at the right rate. Play it at 16,000 and it comes out 27% slower and deeper
(`say.py --wrong-rate`).

**Randomness:** Piper adds a little random variation (`noise_scale`) so it sounds less
robotic. Each run is slightly different, which is why the ears heard "Wong" in one test
and "Wand" in another.

## 2. Speed: what callers actually wait for

| Measurement (this laptop) | Result |
|---|---|
| Load the voice | ~1.4 s, once at startup |
| First sentence **without** warm-up | 4.4 s |
| First sentence **after** warm-up | 0.15 s |
| Real-time factor after warm-up | 0.07 (14x faster than speaking speed) |

**Cold start:** the very first sentence ever took 4.4 s because of one-time setup
inside onnxruntime and espeak-ng. Every later sentence took a fraction of a second. The
mouth now says "Hello." to itself while loading, so the first caller doesn't wait.

**Streaming** (`stream_vs_wait.py`, a 43-word reply that takes 15 s to say):

| Approach | Silence before the bot talks |
|---|---|
| A. Make all the audio, then play | 1.1-1.3 s |
| B. Play each sentence as soon as it's ready | 0.20-0.23 s |

Streaming starts talking **about 5.5x sooner**. The caller doesn't care how long the
whole reply takes to make, only how long the silence lasts. The metric for this is
**time to first audio**.

## 3. Playing while still making: two workers

`play_stream()` uses two **threads** (workers running at the same time), like a kitchen
and a waiter:
- the **kitchen** thread makes sentence audio and puts it in a **queue**;
- the **waiter** (the main thread) takes each piece from the queue and plays it.

With only one worker, the speakers would go silent while each next sentence was made.
This "producer/consumer" pattern is the heart of every real-time voice pipeline. Pipecat,
which the original project uses, is built on the same idea.

## 4. Text that sounds wrong: the round trip test

LLMs write for screens. Piper reads exactly what it's given. To find problems
automatically, `round_trip.py` has the **mouth say** each tricky sentence and the
**ears transcribe** it. The ears write numbers as digits, so for numbers the phonemes
show what was really said.

| Written | Piper said (before cleanup) | After cleanup |
|---|---|---|
| `Dr. Emily Wong` | "with doctor." *(pause)* "Emily Wong" | Doctor Emily Wong |
| `9:00 AM` | "nine zero zero A M" | 9 AM |
| `2026-07-30` | "two thousand twenty six dash zero seven dash thirty" | July 30th, 2026 |
| `2026-07-30T10:00:00Z` | "...dash thirty T ten zero zero zero zero zero Z" | July 30th, 2026 at 10 AM |
| `ID is 3313` | "three thousand three hundred thirteen" | 3 3 1 3 (digit by digit) |
| `555-0101` | "five hundred fifty five dash zero one zero one" | 5 5 5, 0 1 0 1 |
| `15 min` | "fifteen min" | 15 minutes |
| `**Confirmed!**` | "asterisk asterisk confirmed exclamation asterisk asterisk" | Confirmed! |
| `✅` | "white heavy check mark" | *(removed)* |

The cleanup rules live in `voicebot/speech_text.py`, and the mouth runs them
automatically (`clean=True`).

**The ambiguity rule:** only convert text that has one clear meaning. `2026-07-30` is a
standard format, so it can only mean July 30th. `05/06/1985` is May 6th in the US but
June 5th in India. Guessing wrong would read out the wrong birth date to a patient, so
it's left alone. The right fix is in the brain's instructions (Stage 4): "write dates in
words".

**Known limits:**
- Names: espeak says "Wong" like "Wung". Real systems fix this with a pronunciation
  dictionary (a list of names and how to say them).
- `05/15/1985` style dates are left alone on purpose (see above).

## 5. Automatic tests

`tests/test_speech_text.py` holds 19 pairs of "what the LLM might write" and "what the
mouth should get". Run them all with:

```powershell
.venv\Scripts\python -m pytest
```

Writing the tests caught a mistake in my own expectations: I expected "#42" to be read
digit by digit, but the rule (on purpose) only does that for 3 or more digits, since
"number forty-two" is how people say it. Tests make you decide exactly what "correct"
means.

---

## How this connects to the original project

| Original project | My version |
|---|---|
| `PiperTTSService(voice="en_US-lessac-medium")` inside the Pipecat pipeline | Same voice, through Piper directly so I can see and time each step |
| `import piper` | `import piper_tts`: Piper 1.9 renamed the package, and the old name will stop working in Piper 2.0 |
| `sanitize_for_tts()` **deletes** dates and timestamps | `prepare_for_speech()` **converts** them. Deleting makes the bot say "Your appointment is on." with the date missing |
| `sanitize_for_tts()` also deletes sentences that claim "booked" or "verified" when no tool ran | That's a safety check, not speech cleanup. Mixing them makes both harder to test. Safety checks belong with the tools (Stage 7) |
| Removes the final period "so TTS doesn't say 'dot'" | In my tests Piper never said "dot". Periods help Piper end sentences naturally |
| LLM output split into sentences before TTS | Same idea: Piper splits sentences itself, and `play_stream()` plays each as soon as it's ready |

## Code walkthrough

**`voicebot/tts.py`**
1. `voice_file()` finds the voice in your user folder's `.cache`, downloading it the first time.
2. `TextToSpeech.__init__` loads the voice, sets the speed (`length_scale = 1 / speed`),
   and warms up by saying "Hello." to itself.
3. `stream()` cleans the text, then yields a `Sentence` (audio, phonemes, time ready)
   for each sentence as Piper makes it.
4. `speak()` collects all the sentences into one piece of audio.

**`voicebot/speech_text.py`**: eight steps, in order: remove emoji, remove markdown,
convert computer dates and times, expand titles, fix times, expand short forms, read
IDs and phone numbers digit by digit, then tidy the spaces. The order matters: "#3313"
must become "number 3313" before the "#" symbols are removed.

**`voicebot/audio.py`**: `play_stream()` is the kitchen-and-waiter code. `resample()`
draws each new sample on a straight line between its two nearest old samples.

---

## Interview questions I can answer now

**How does neural text-to-speech work?**
Text is converted to phonemes (speech sounds) by a pronunciation library, then a neural
network like VITS turns the phonemes straight into audio samples.

**What latency metric matters most for TTS in a voice bot?**
Time to first audio. Streaming sentence by sentence cut the silence from 1.1 s to 0.2 s
for a 15-second reply.

**What's a cold start, and how did you handle it?**
The first synthesis took 4.4 s because of one-time setup, and later ones took 0.15 s.
I warm the model up at startup, so no caller ever hits that delay.

**How do you play audio while the rest is still being generated?**
A producer thread makes audio and puts it on a queue; the main thread plays from the
queue. That way the speaker never waits for the next sentence to be made.

**What's text normalization, and why is it needed?**
Turning text written for screens into text written for speaking: dates, times, IDs,
markdown, emoji. I found the problems by having my speech-to-text transcribe my
text-to-speech, then wrote rules and 19 unit tests.

**How did you handle ambiguous text like 05/06/1985?**
I don't guess. It could be May 6th or June 5th, and reading out the wrong birth date is
worse than reading it awkwardly. The fix is to tell the LLM to write dates in words.

**Why do the ears and the mouth use different sample rates?**
Each model was trained at its own rate: Whisper at 16 kHz, this Piper voice at 22.05 kHz.
Audio is resampled when it moves between them, and must be played at its own rate.

---

## Experiments to try
1. `say.py --wrong-rate`: hear 22,050/s audio played at 16,000/s.
2. `say.py --speed 1.3` and `--speed 0.8`.
3. `stream_vs_wait.py --play`: hear the difference in silence before the bot talks.
4. `round_trip.py --raw`: see every problem before the cleanup.
5. Find a sentence that still sounds wrong with `say.py`, add a rule to
   `speech_text.py`, add a test for it, and run `pytest`.
6. `say.py --voice en_US-amy-medium` to try another voice (downloads about 60 MB).
