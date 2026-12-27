---
title: Voice AI Receptionist
emoji: 📞
colorFrom: indigo
colorTo: pink
sdk: docker
app_port: 7860
pinned: false
short_description: Real-time voice receptionist that books appointments
---

# Riverside Clinic: AI voice receptionist (English + हिंदी)

Talk to an AI receptionist for a made-up clinic, live, in your browser. It books, moves and
cancels appointments, registers new patients and answers questions from the clinic's own
documents, in English, Hindi or Hinglish. You can talk over it to interrupt, like a real call.

**Try it:** press the green button, allow the microphone, and talk. Chrome or Edge with
headphones work best. If the microphone doesn't start here, open the app on its own page:
APP_URL

- **Access code:** calls need one, so the free AI quota goes to invited visitors. Ask the person who shared this link.
- **Made-up patients to try:** John Doe (born May 15, 1985), Jane Smith (born Aug 22, 1992). Or say *"I'm new here"*.
- **Things to say:** *"What appointments do I have?"*, *"Can I see Dr. Wong next Wednesday morning?"*,
  *"Do I need to fast before a cholesterol test?"*, *"मुझे सोमवार को डॉक्टर मेहता से मिलना है।"*
- **Privacy:** your speech is sent to Groq (speech-to-text and the language model) so the receptionist can reply.
  The app doesn't save recordings, and the demo database starts fresh, with only made-up data, every time the Space restarts.

**How it's built** (pipeline, measurements, design decisions): GITHUB_URL
