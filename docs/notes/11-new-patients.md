# Stage 11: New patients can register by phone

**Goal:** until now the bot only worked for people already in the database. A new caller
failed verification and could never book. A real receptionist says "No problem, let me
register you", so now the bot can too, safely.

**What I built**
- `db/migrations/004_one_patient_per_person.sql`: the database refuses duplicate patients
- `clinic/identity.py`: `register()`, plus `check_new_patient()`, `tidy_name()`, `phone_digits()`
- `clinic/api.py`: `POST /calls/register`
- `voicebot/tools.py`: the `register_new_patient` tool, through the same confirmation rule as booking
- `voicebot/prompts.py`: how to welcome and register a new caller
- The call screen shows a "Register new patient" card
- `labs/07_tools/scenarios.py`: a new scripted call, `newpatient`
- 11 new tests (138 in total)

---

## 1. The rules, and why each one exists

| Rule | Why |
|---|---|
| Details are read back, and nothing happens until the caller says yes | Names and numbers are easy to mishear over the phone (the same `_confirm_first` as booking) |
| A name must be letters (with spaces, `-`, `'` or `.` between parts) | Catches mishearings and junk like "R2D2"; still allows "Mary-Ann", "O'Brien", "José" |
| Date of birth: not in the future, not more than 120 years ago | Catches a misheard year |
| Phone: 7 to 15 digits | The international maximum is 15 |
| **No duplicates**, enforced by a unique index in the database | Name + date of birth is how callers prove who they are; two identical patients could never be told apart. The index also wins the race if two calls register the same person at once |
| Registering details that already exist **counts as a failed attempt** and does **not** verify the call | Otherwise "register" would be a free, unlimited way to test whether someone is a patient here |
| Not on a call that's already verified, and not after 3 failed attempts | One identity per call; the same lock as verification |
| Success verifies the call as the new patient | So they can book straight away |
| The phone number is shown as "(ends in 3210)" in logs and on screen | Personal details: show only what's needed. Birth dates were already hidden |
| Every attempt is in the audit log, without the birth date or phone number | Same rule as Stage 7 |

## 2. What testing with the real AI taught me

I added a scripted new-patient call to the evaluation set. It's graded on what ends up in
the database, not on what the bot *says*. The first runs failed, each for a different reason:

1. **The AI didn't wait.** After the registration tool said "read it back first", it also
   tried to book in the same turn. The clinic API refused (not verified yet), so it was
   safe, but sloppy. The read-back now also says "they aren't registered yet, so don't book anything".
2. **"11 AM isn't available"**, which was false. The bot had offered three times, and when
   the caller asked for another time on the list, it said that time was taken. The prompt
   now says: look in the FULL list of free times before saying a time is taken.
3. **Callers had to say yes twice.** The bot asked "Shall I book that?", and only then called the
   tool, which (by the code's rule) asked again. I first added a prompt rule, and it didn't
   help. The real cause was **our own tool descriptions**, which said "only after they have
   said yes". The model obeyed the description. Now the descriptions say the same as the
   code: call the tool straight away; its first answer is the read-back. **Lesson: tool
   descriptions are instructions too, and they must agree with the prompt and the code.**
4. **The free plan's daily limits.** On Groq's free plan, gpt-oss-120b and gpt-oss-20b each allow
   **100 requests per day**, and one turn with tools uses 2 to 4 of them. After that the bot
   falls back to weaker models, which make more mistakes (one even invented a caller's name
   and tried to verify it; the clinic system refused). **Before an interview demo: don't
   test heavily that day, or use a paid tier.**

After the fixes, the new-patient call **passed 2 out of 2** with exactly one "yes" per action:

```
Caller: Hi, I've never been to your clinic before. I'd like a check-up with Doctor Mehta on Monday.
Bot:    Sure, I can help you register. May I have your first name, please?
Caller: My name is Priya Sharma, born March fourteenth, 1995, and my phone number is 98765 43210.
          [register_new_patient -> needs_confirmation]
Bot:    You want to register Priya Sharma, born March fourteenth, 1995, phone number 9876543210. Is that correct?
Caller: Yes, that's all correct.
          [register_new_patient -> registered]
Bot:    Great, Dr. Rahul Mehta is free at 9:00 AM, 9:30 AM, or 10:30 AM on Monday. Which time works best?
Caller: Eleven AM, please.
          [book_appointment -> needs_confirmation]
Bot:    You'd like an appointment with Dr. Rahul Mehta on Monday at 11:00 AM for a check-up. Is that correct?
Caller: Yes, please book it.
          [book_appointment -> booked]
Bot:    Your appointment with Dr. Rahul Mehta is booked for Monday at 11:00 AM.
```

The security scenarios (snooping, family, injection, guessing) still pass, and so does booking. Reschedule
couldn't be rechecked the same day because of the daily limits; its rules are covered by the automated tests.

## Interview questions I can answer now

**How does a new caller get registered safely?**
The bot collects the name, date of birth and phone number, reads them back, and only
registers after a yes, enforced in code. The clinic API validates the details, refuses
duplicates with a unique index, and then verifies the call as the new patient.

**Couldn't someone use registration to find out who's a patient?**
Registering details that already exist doesn't verify the call, and it counts as a failed
attempt. After 3 attempts the call is locked, so registration is no better for probing than
verification.

**Why a unique index rather than checking in Python first?**
A check-then-insert has a race: two calls registering the same person at the same instant
would both pass the check. The index makes the database refuse the second, every time (the
same lesson as double booking in Stage 6).

**What did you learn about tool descriptions?**
They're instructions the model follows. Mine said "only after the caller says yes", which
contradicted the code's own confirmation step, so callers had to say yes twice. Prompt, tool
descriptions and code must all describe the same flow.

## Experiments to try
1. Call and say you're new. Then call again and verify with the same details.
2. Try registering as "John Doe, May 15, 1985": it's refused, and it counts as an attempt.
3. Give a birth year of 2030 and listen to how the bot asks you to check it.
