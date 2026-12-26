# Stage 2: The ears (speech-to-text)

**Goal:** turn a caller's voice into text the brain can read, fast enough for a live
conversation, on my laptop's processor.

**What I built**
- `voicebot/` is the start of the real app:
  - `audio.py`: recording and saving audio (the tested Stage 1 code, moved here to be reused)
  - `stt.py`: the "ears", a `SpeechToText` class wrapping faster-whisper
- `labs/02_ears/` has the experiments:
  - `transcribe.py`: turns a recording into text and shows the timing
  - `listen.py`: talk into the mic and see your words, over and over
  - `compare_models.py`: compares models on speed and accuracy
  - `test_audio/`: two recordings with known words, from the original project

**Experiments vs real app:** `labs/` holds code I write to learn and measure.
`voicebot/` holds code the finished app will use. When something works in a lab, it
moves into `voicebot/` so later stages reuse it instead of copying it.

---

## 1. How Whisper turns sound into words

Whisper is OpenAI's open speech recognition model, trained on about 680,000 hours of
audio with transcripts.

1. **Sound becomes a picture.** The audio is cut into slices every 10 ms (like Stage 1's
   chunks, but smaller). For each slice it measures how loud each of 80 pitch bands is.
   The result is a **spectrogram**: time across, pitch up, brightness for loudness.
   Different speech sounds make different shapes in this picture.
2. **The encoder** is a neural network that "looks at" the whole picture and turns it into
   numbers describing what sounds are where.
3. **The decoder** writes the text one **token** (a word or piece of a word) at a time.
   Each token is chosen from the audio plus the words already written, which is the same
   way an LLM writes text.

**Whisper always works on a 30-second window.** Shorter audio is padded with silence.
So a 2.9-second clip took about as long as a 6.4-second one (0.52 s vs 0.56 s with
tiny.en). What matters for a voice bot is the time per sentence, not per second of audio.

## 2. faster-whisper, CTranslate2 and quantization

- **faster-whisper** runs the same Whisper models on **CTranslate2**, an engine built to
  run this kind of model fast on ordinary processors.
- **Quantization** (`compute_type="int8"`): a model is millions of numbers. Storing each
  one as an 8-bit whole number instead of a 32-bit decimal makes the model 4 times
  smaller and faster on a laptop, for a very small accuracy loss. The LLMs in the original
  project use the same trick at 4 bits.

## 3. Choosing a model: what I measured

Booking test file (6.4 s, computer voice), laptop processor, int8, beam size 1:

| Model | Size of brain | Download | Time per sentence | Word errors |
|---|---|---|---|---|
| tiny.en | 39 million numbers | 74 MB | ~0.6 s | 6% |
| base.en | 74 million | 141 MB | ~1.1 s | 6% |
| distil-small.en | 166 million | 320 MB | ~3.0 s | 0% |

`.en` models only know English, which makes them more accurate for English at the same
size. `distil-` models are smaller "students" trained to copy a bigger model.

The 6% for tiny and base is one "error": they wrote "January 1" instead of "January 1st".
They didn't mishear anything.

**My own voice** ("Hi, I would like to book an appointment" on a laptop mic) was harder.
Without help, every model got "book" wrong: "look an", "look in", "put an". Real voices
on real mics are much harder than clean computer voices, so always test with both.

**Decision: base.en.** A voice bot has about 1-2 seconds to start answering. The
original project uses distil-small.en, which is fast on a Mac but takes ~3 s here,
leaving no time for the brain and the mouth. tiny.en is fastest but makes more mistakes,
and this app has to hear names and birth dates correctly to check who's calling.

Using 6 processor threads instead of the default made it about 15% faster. I kept the
default for now, because later the ears will share the processor with the mouth.

## 4. The topic hint (`initial_prompt`)

You can give Whisper some text to treat as "what was said just before". I used:

> A caller is phoning a medical clinic to book, reschedule or cancel an appointment.

With this hint, **all three models** heard "book an appointment" correctly. The hint makes
words like "book" and "appointment" more likely.

**Risks:** keep the hint short and true to what callers say. A hint can push Whisper
toward words that weren't spoken, and on silence a model may "hear" words from the hint.
Use `--no-hint` to compare. faster-whisper also has `hotwords` for boosting specific
words, such as doctor names.

## 5. Measuring speed fairly

- **Load once, reuse.** Loading base.en takes 1-3 s (much longer when it first
  downloads). Transcribing takes ~1 s. A bot that loaded the model for every sentence
  would add seconds to every reply. `listen.py` loads the model before its loop.
- **Warm-up run.** The first transcription does one-time setup, so
  `compare_models.py` runs once without timing it.
- **Median of 3 runs.** Timings jump around; the middle value ignores one-off hiccups.
- **Real-time factor** = time taken / audio length. Below 1.0 means faster than real
  time. Because of the 30-second window, it looks better for long audio than it really is
  for short sentences.

## 6. Measuring accuracy: word error rate (WER)

WER = (words swapped + words missed + words added) / words expected.

`compare_models.py` finds the smallest number of those fixes with an **edit distance**
table, the same idea as spell-checkers. Before comparing, it lowercases and drops
punctuation so "Hello," matches "hello".

**Caveat:** WER counts "1" vs "1st" as an error even though the meaning is the same.
Real evaluations normalize numbers and spellings first.

## 7. Two more ideas from the code

- **Greedy vs beam search** (`beam_size`). Greedy (1) picks the most likely next token
  each time. Beam search (5, Whisper's default) keeps 5 candidate sentences and picks the
  best at the end: slower, sometimes more accurate. For live speech I chose speed.
- **Generators are lazy.** `model.transcribe()` returns right away without doing any
  work. The transcription happens while you loop over the `segments` it returned. If you
  time only the `transcribe()` call, it looks impossibly fast. My code times the loop too.

---

## How this connects to the original project

| Original project | What it does | My version |
|---|---|---|
| `app/voice/server.py`: `WhisperSTTService(model="distil-small.en", device="cpu")` | Pipecat's ready-made Whisper step inside the live pipeline | Same model library, but base.en with a topic hint, chosen by measuring on my laptop |
| `pyproject.toml`: `mlx-whisper` | A Mac-only (Apple chip) Whisper | Not needed on Windows |
| `audio_test_fixtures/*.wav` | Test recordings made with the Piper voice | Copied into `labs/02_ears/test_audio/` |

In Stage 8, Pipecat will call the ears for me. Knowing what happens inside will help me
tune and debug them.

## Code walkthrough

**`voicebot/stt.py`**
1. Hides a harmless Windows download warning, then imports faster-whisper.
2. `DEFAULT_MODEL` and `CLINIC_HINT` record my decisions, with the measurements beside them.
3. `Transcript` is a small container for the text, timestamps and timings.
   `real_time_factor` is calculated from them.
4. `SpeechToText.__init__` loads the model once (int8, on the processor) and times it.
5. `transcribe()` converts 16-bit numbers to decimals if needed, runs Whisper with
   English, greedy decoding and the hint, then collects the segments, which is where the
   real work happens.

**`labs/02_ears/transcribe.py`**: loads the model, reads any audio file with
`decode_audio` (it converts to 16 kHz for you), transcribes, and prints the text,
timestamps and timing.

**`labs/02_ears/listen.py`**: loads the model once, then loops: wait for Enter, record,
transcribe, print. Ctrl+C stops it.

**`labs/02_ears/compare_models.py`**: for each model, loads it, does a warm-up run,
times 3 runs, and scores the text with WER. Prints a comparison table.

**Why each lab script starts with `sys.path.insert(...)`:** Python looks for imports
next to the script being run. These lines also point it at the project folder, so
`import voicebot` works. A cleaner fix (making the project installable) comes later.
*(Done in Stage 9: `pip install -e .` with a `pyproject.toml`, and the lines are gone.)*

---

## Interview questions I can answer now

**How does Whisper work?**
It turns audio into a spectrogram (loudness of each pitch band over time). An encoder
network reads that picture, and a decoder writes text one token at a time, like an LLM
that listens.

**Why faster-whisper instead of OpenAI's original code?**
Same models on a faster engine (CTranslate2), with 8-bit quantization. That makes it
practical on a laptop processor.

**How did you pick the speech model?**
I measured tiny.en, base.en and distil-small.en on my hardware for time per sentence and
word error rate. distil-small was most accurate but took 3 s, too slow for a
conversation. I chose base.en at about 1 s.

**How do you measure speech-to-text accuracy?**
Word error rate: swapped + missed + added words, divided by the words expected,
computed with an edit distance. Normalize case, punctuation and numbers first, or you
count harmless differences as errors.

**How did you improve accuracy on domain words?**
I gave Whisper a one-sentence topic hint as its initial prompt. On my real recording, it
fixed "look an appointment" to "book an appointment" for every model.

**Why does a 2-second clip take as long as a 6-second clip?**
Whisper pads everything to a 30-second window, so the encoder's work is fixed.

**Why load the model once?**
Loading takes seconds and transcribing takes about one. Reloading per request would add
seconds to every reply.

---

## Experiments to try
1. Run `listen.py` and say your name and birth date. Names and numbers matter most for
   this app. How often is it right?
2. Run `transcribe.py --no-hint` on your recording, then without `--no-hint`.
3. Run `compare_models.py --beam-size 5`. Is it more accurate? How much slower?
4. Run `compare_models.py --models tiny.en base.en small.en` (downloads small.en, roughly 500 MB).
5. Record 5 seconds of silence and transcribe it. Does Whisper "hear" anything?
