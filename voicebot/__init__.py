"""
voicebot: the real app, built up one stage at a time.

    audio.py  - record, save, play, resample audio    (Stages 1-3)
    stt.py    - the "ears": speech to text            (Stage 2)
    tts.py    - the "mouth": text to speech           (Stage 3)
    speech_text.py - cleans text before it's spoken  (Stage 3)
    config.py - private settings from .env            (Stage 4)
    prompts.py - the receptionist's instructions      (Stage 4)
    llm.py    - the "brain": chat with an LLM         (Stage 4)
    sentences.py - cuts the brain's text into sentences (Stage 4)
    listener.py - knows when the caller stops talking (Stage 5)
    conversation.py - the voice bot: takes turns     (Stage 5)
    tools.py  - the brain's tools for booking         (Stage 7)
    realtime.py - our parts plugged into Pipecat      (Stage 8)
    server.py - the voice server and call page        (Stage 8)

Experiments live in labs/. Code that works and gets reused moves in here.
"""
