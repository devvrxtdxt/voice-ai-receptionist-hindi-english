"""
clinic: the appointment system (Stage 6). It's separate from the voice bot on purpose.

    db.py          - connecting to Postgres, running migrations
    seed.py        - sample doctors, patients and appointments
    scheduling.py  - slot and availability rules (pure Python, no database)
    booking.py     - booking, cancelling, rescheduling (talks to the database)
    api.py         - the web API (FastAPI) that the voice bot will call
    manage.py      - command line: migrate, seed, reset

The voice bot is one "client" of this system. A website or a front-desk app
could use the same API, and the rules hold for all of them.
"""
