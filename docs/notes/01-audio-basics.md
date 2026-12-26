# Stage 1: Audio basics

**Goal:** understand what audio looks like to a computer, because every other part
of a voice assistant (ears, mouth, interruptions) works on these numbers.

**What I built**
- `labs/01_audio/record.py` records my voice, saves it as a WAV file, and plays it back.
- `labs/01_audio/inspect_audio.py` reads the WAV file, shows what's inside it, draws a
  loudness chart, and finds where I was speaking.

---

## 1. Sound becomes numbers

Sound is air pressure going up and down very quickly. A microphone measures that
pressure many times per second. Each measurement is one number, called a **sample**.

Three settings describe digital audio:

| Setting | Our value | Meaning |
|---|---|---|
| Sample rate | 16,000 per second (16 kHz) | How many measurements per second |
| Sample size | 16 bits (2 bytes) | How precise each measurement is: a whole number from -32,768 to 32,767 |
| Channels | 1 (mono) | How many microphones. Speech AI doesn't need stereo |

This format (plain numbers, 16 bits each) is called **16-bit PCM**. It's the format the
whole project passes around.

### Why 16 kHz?
- To capture a sound of a certain pitch, you must measure at least **twice as fast** as
  that pitch. This is called the Nyquist rule. 16 kHz captures sounds up to 8 kHz, and
  most of what makes speech understandable is below that.
- Whisper (speech-to-text) and Silero VAD (voice detection) are trained on 16 kHz audio.
- Music uses 44.1 or 48 kHz. 16 kHz is 3 times less data than 48 kHz, so it's cheaper to
  send and process.

### How much data is that?
16,000 samples x 2 bytes = **32,000 bytes per second** (about 32 KB/s). A 5-second
recording is 160,000 bytes.

## 2. WAV files

A WAV file is a **44-byte header** followed by the raw samples. The header says "1
channel, 16 bits, 16,000 per second", so a player knows how to read the numbers.
`inspect_audio.py` proves this: file size = 44 header bytes + the audio bytes.

## 3. Chunks: working on audio as it arrives

A live call never "finishes", so you can't wait for the whole recording. Real-time
systems cut audio into small **chunks** (audio people also call them frames) and handle
each one as it arrives.

We use **20 ms chunks**: 320 samples = 640 bytes. That's small enough to react quickly
and big enough to measure. The original project uses exactly this size.

## 4. Loudness: RMS and decibels

- **Peak** is the biggest number in the recording. If it hits 32,767, the sound was too
  loud and got cut off. This is called **clipping**, and it sounds distorted.
- **RMS** (root mean square) is the average loudness: square every sample, take the
  average, then the square root. Squaring makes negative numbers positive, so both
  halves of a sound wave count.
- **Decibels (dBFS)** put loudness on a scale people find easier to read. 0 dB is the
  loudest the file can hold. Each -6 dB is about half as loud. Around -60 dB is very
  quiet.

## 5. A simple voice detector (VAD)

A **voice activity detector** answers "is someone speaking right now?" for each chunk.
It tells the assistant when you started talking, and when you finished so it can reply.

Ours is the simplest kind, based on loudness:
1. Measure the loudness of every 20 ms chunk.
2. Guess the background noise from the quietest 10% of chunks.
3. Call a chunk "speech" if it's at least 15 dB louder than the background.
4. Don't end a speech segment for short pauses between words (under 200 ms).

**Its weakness:** anything loud counts as speech. A cough, a keyboard click, a fan or a
TV fools it. In my test file, a 0.1-second click was wrongly reported as speech. That's
why the real project uses **Silero VAD**, a small neural network trained to recognize the
sound of a human voice. It gives a probability per chunk instead of just "loud or quiet".

---

## 6. What my first real recording taught me

My fake test file worked perfectly. My real voice broke the detector, and the fix taught
me more than the code did.

**The symptom:** the detector said I spoke for 4 of the 5 seconds, including the pauses.

**Finding the cause:**
1. The first 1.0 second of the recording was **digital silence**: every sample was 0 or
   ±1. A real room is never that quiet; even a silent room through a laptop mic measured
   about -64 dB. The mic was still switching on.
2. My noise guess used the quietest 10% of chunks. 20% of the chunks were that digital
   silence, so the guess came out at -90 dB instead of -64 dB.
3. The speech line (guess + 15 dB) landed at -75 dB, below ordinary room noise. So every
   moment after the mic switched on counted as "speech".

**The fixes:**
- `inspect_audio.py` now skips chunks quieter than -80 dB when guessing the background
  noise. The speech line moved to -49 dB, and the detector found my 4 separate phrases.
- `record.py` now switches the mic on, throws away the first second, and only then says
  "speak now!". It uses an **input stream** (a non-stop flow of audio from the mic), the
  same idea the live voice bot uses.

**Lessons:**
- Test with real data, not just clean fake data.
- A simple guess (the quietest 10%) can be thrown off by data that isn't what you assumed.
- Look at the raw numbers when something seems wrong. The chart showed exactly -90 dB,
  which pointed straight at the cause.

**Interview version:** "My voice detector marked everything as speech. I looked at the
raw samples and found the mic sent a second of pure zeros while switching on. That
skewed my background-noise estimate, so I excluded digital silence from the estimate and
added a one-second mic warm-up."

---

## How this connects to the original project

| Original project | What happens | Stage 1 idea |
|---|---|---|
| `app/frontend/index.html`, `downsampleAndConvertToPCM16` | The browser's mic gives decimal numbers from -1 to 1, usually at 44.1 or 48 kHz. The page averages neighboring samples down to 16 kHz, scales them to 16-bit whole numbers, and sends them to the server | Sample rate, PCM16 |
| `app/voice/server.py`, `AudioFrameSerializer` | The server receives the bytes and labels them "16,000 per second, 1 channel" | WAV header idea, without the file |
| `app/voice/pipeline.py`, `chunk_size = 640` | Test audio is fed in 20 ms chunks | Chunks |
| `app/voice/server.py`, `VADParams(start_secs=0.3, stop_secs=0.2, ...)` | Speech must last 0.3 s to count as "started"; 0.2 s of silence means "stopped" | Our `--gap-ms 200` |
| Piper (the "mouth") | Produces speech at 22,050 samples per second | Different parts can use different sample rates |

## Code walkthrough

**`record.py`**
1. Sets the three audio settings: 16,000 per second, 1 channel, 2 bytes per sample.
2. `sd.rec()` starts recording in the background; `sd.wait()` waits until it's done.
3. `describe()` prints the number of samples, size, peak and RMS. It warns if the
   recording is silent (mic muted or blocked by Windows) or clipped.
4. `save_wav()` writes the header settings, then the samples as raw bytes.
5. `sd.play()` plays the samples back through the speakers.

**`inspect_audio.py`**
1. `read_wav()` reads the header and turns every 2 bytes back into one number
   (`np.frombuffer`).
2. `loudness_per_chunk()` reshapes the long list into rows of 320 samples, one per
   chunk, and computes each row's RMS in decibels in one step. numpy does math on whole
   tables at once, which is much faster than a Python loop.
3. The main function sets the speech line at background noise + 15 dB.
4. `find_speech()` walks through the chunks and joins loud ones into segments,
   ignoring short pauses.
5. `draw_chart()` prints a bar per 100 ms so you can see your voice.

---

## Interview questions I can answer now

**Why do speech systems use 16 kHz audio?**
Speech information is mostly below 8 kHz, and you need to sample at twice the highest
frequency (Nyquist), so 16 kHz is enough. Models like Whisper are trained on it, and it's
a third of the data of 48 kHz.

**How much bandwidth does one caller's audio take?**
16,000 samples x 2 bytes = 32 KB per second, one way. A 20 ms chunk is 640 bytes.

**Why process audio in chunks instead of whole files?**
A live conversation has no end, and we want to react while the person is still
speaking. 20 ms chunks keep the delay low.

**What is a VAD, and why not just use loudness?**
It detects when someone is speaking, so the bot knows when to listen and when to reply.
Loudness-based detection is fooled by any noise. A neural VAD like Silero recognizes the
pattern of a human voice and gives a probability.

**What's clipping?**
When the sound is louder than the format can hold, the tops of the wave get cut off at
the maximum value, which sounds distorted.

---

## Experiments to try
1. Record yourself speaking normally, then whispering. Compare the dB numbers.
2. Tap your keyboard while recording, and watch the simple VAD call it speech.
3. Run `inspect_audio.py --gap-ms 50` and watch one sentence split into pieces. Then try
   `--gap-ms 1000`.
4. Change `SAMPLE_RATE` in `record.py` to `8000` and listen. It sounds like an old phone
   call, because 8 kHz can only capture sounds up to 4 kHz.
