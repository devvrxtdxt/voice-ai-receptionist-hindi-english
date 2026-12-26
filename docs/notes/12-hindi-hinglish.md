# Stage 12: Hindi and Hinglish callers

**Goal:** callers can speak English, Hindi, or a mix (Hinglish), switch any time, and
always get an answer in their language, in a voice that pronounces it properly.

**What I built**
- `voicebot/cloud_stt.py`: **cloud ears**, Whisper large-v3-turbo on Groq, with a hint of
  the clinic's words, a fallback chain, and filters for invented words
- `voicebot/languages.py`: which language a text is in (by script), and the per-turn
  "[spoken in Hindi]" note for the brain
- `voicebot/tts.py`: a second voice, `hi_IN-priyamvada-medium` (female, to match)
- `voicebot/realtime.py`: each sentence goes to the voice for its script; the page is
  told each turn's language and which Whisper heard it
- `voicebot/speech_text.py`: a Hindi mode that skips the English-only cleanup
- `voicebot/prompts.py`: language rules, and a bilingual greeting
- `voicebot/server.py`: `EARS=cloud` (default) or `EARS=local`; both voices loaded at startup
- The call screen shows the language of every message, which Whisper heard it, and which voice is speaking
- `tests/test_hindi.py`: 8 tests, with a pretend Groq client

---

## 1. The pipeline, now in two languages

```
caller audio -> Silero VAD -> Whisper large-v3-turbo on Groq  -> text + language ("hi" / "en")
             -> brain (gets "...words... [spoken in Hindi]")   -> reply in that language
             -> for each sentence: Devanagari? -> Hindi voice (Priyamvada)
                                   otherwise   -> English voice (Lessac)
```

## 2. The ears: why the cloud, and the trade-offs

My laptop ears (`base.en`) only know English. A Whisper big enough for good Hindi is far
too slow on this CPU. Groq runs the largest Whisper on its own chips:

| Test (computer-voiced lines) | Result |
|---|---|
| Hindi, 4 s | heard in 0.89 s, in Devanagari |
| Hindi with a name and a date, 6 s | 0.39 s: "मेरा नाम प्रिया शर्मा है… 14 मार्च 1995" |
| English, 3.6 s | 0.26 s, but "Doctor Wong" became "Dr. One Gone"... |
| ...the same with a hint of the doctors' names | "Dr. Wong" every time |
| In the live call | 520-790 ms (the laptop's English Whisper took ~1.2 s) |

**The costs, and what handles each one:**
- **Privacy:** callers' audio now leaves the laptop (before, only text went to the LLM).
  `EARS=local` switches back to laptop-only ears (English only).
- **Free plan: 100 requests a day per Whisper model**, and every pause in a sentence is
  one request. When one model is used up, the next is tried (turbo → large-v3), and
  finally the laptop's English Whisper, so the bot **never goes deaf**.
- **Invented words:** Whisper sometimes "hears" phrases from its training subtitles in
  near-silence ("Thank you.", "धन्यवाद"). They're dropped only when Whisper's own numbers
  say it doubts there was speech, so a caller really saying "thank you" is kept.
- **Urdu script:** spoken Hindi and Urdu sound almost the same, and Whisper sometimes writes
  Hindi speech in Urdu (Arabic) script, which our Hindi voice can't read. If that happens, the
  piece is sent again marked as Hindi.

## 3. The mouth: one voice per script, and a conclusion I had to correct

Piper's Hindi voice reads **Devanagari**; the English voice reads **Latin letters**.

- **My first conclusion was wrong.** In my first experiment, "Dr. Mehta के साथ" seemed to
  make the Hindi voice stop after "Doctor". So I built code to split sentences word by word
  between the two voices. Then I looked again: I had only listened to the **first
  sentence**. The "." in "Dr." had made Piper treat it as a sentence on its own, and the rest
  was read fine. The Hindi voice reads English words inside a Hindi sentence itself, which
  sounds more natural than switching voices mid-sentence. So I threw the splitting code
  away: **one voice per sentence**, picked by script. Lesson: check the whole output before
  drawing a conclusion, and delete code that solves a problem you don't have.
- **What really is a problem:** Hindi written in English letters ("theek hai") is read badly by
  **both** voices, with English sounds. So the brain must write Hindi in Devanagari.
- Numbers are fine: the Hindi voice reads "28 दिसंबर" and "11 बजे" as Hindi words.
- Text cleanup has a Hindi mode: the English rules ("14:00" → "2 PM", "Dr." → "Doctor") would put
  English words into Hindi sentences.

## 4. The brain: replying in the right language

Three things, each found by testing:
1. **Write Hindi in Devanagari, always**, including English words Indians use and names
   (अपॉइंटमेंट, डॉक्टर मेहता). A rule alone wasn't enough for the weaker model when the caller's
   Hindi was typed in English letters. An **example** in the prompt helped: models follow
   examples better than rules.
2. **Tools always take English:** names in English letters (प्रिया शर्मा → Priya Sharma) and
   dates as YYYY-MM-DD. The clinic's records are in English letters, so a Devanagari name
   would never match.
3. **Language switching:** in a live test the caller switched from Hindi to English, and the bot
   **answered in Hindi**: the model kept the conversation's language. Fix: every caller
   message now ends with a note from Whisper, like `[spoken in English]`, and the prompt says
   to answer in that language. After the fix, Hindi got Hindi and English got English, even
   on the weakest model.

## 5. Results (live call in the browser, with computer-voiced test lines)

| Caller | Heard as | Bot (model) | Voice |
|---|---|---|---|
| नमस्ते, Dr. Mehta किन दिनों में बैठते हैं? | हिंदी, 705-787 ms | डॉक्टर मेहता सोमवार से शुक्रवार, सुबह 9 से शाम 5 बजे तक बैठते हैं।… (gpt-oss-120b, then qwen) | Priyamvada |
| Thanks, and which days does Dr. Wong work? | English, 519-537 ms | Dr. Wong works Monday, Wednesday, and Friday, from 10 AM to 6 PM… | Lessac |

**Not tested yet:** a full booking in Hindi (verification with a Hindi-spoken name and date
of birth, then booking). The free plan's daily limits ran out the same day. That's the
first thing to try with fresh quota.

## Interview questions I can answer now

**How does your bot handle Hindi and Hinglish?**
Cloud Whisper large-v3-turbo transcribes and detects the language of every piece of speech.
The brain gets each turn tagged with that language and replies in it, writing Hindi in Devanagari.
Each sentence goes to a Piper voice for its script.

**Why cloud speech-to-text, when everything else is local?**
The laptop's CPU can't run a Whisper big enough for good Hindi in real time. The trade-off is
privacy (audio leaves the machine) and free-plan limits, so it's a setting, with a fallback
chain that ends at the local English model.

**How do you pick the TTS voice?**
By script, per sentence: any Devanagari means the Hindi voice. I first split by word, then found
I'd misread my own test, so I simplified it.

**What was hard about mixing languages?**
Three things. Scripts: Romanised Hindi sounds wrong in any voice. Identity: the records are in
English letters. Stickiness: models keep answering in the conversation's language. Each fix was
small, but I only found them by testing.

## Experiments to try
1. Call and speak Hindi, then English, then Hinglish. Watch the language tags.
2. Start the voice server with `EARS=local` and speak Hindi: the English-only ears can't follow.
3. Ask for an appointment in Hindi, and verify with your name and date of birth in Hindi.
4. In `languages.py`, remove the `[spoken in ...]` note and switch languages mid-call.
