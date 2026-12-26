-- Migration 001: the clinic's tables.
-- Migrations run once each, in order (see clinic/db.py). Never edit a migration
-- that has already run: add a new numbered file instead.

-- btree_gist lets one "no overlap" rule mix a plain column (doctor_id, checked
-- with =) and a time range (checked with && for "overlaps"). It comes with
-- Postgres but has to be switched on.
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- The clinic's time zone, in one place. Times are STORED in UTC (one global
-- clock, no confusion), and turned into clinic time only to check working
-- hours and to talk to callers. Python reads it from here too.
CREATE FUNCTION clinic_timezone() RETURNS text
    LANGUAGE sql IMMUTABLE AS $$ SELECT 'Asia/Kolkata' $$;

CREATE TABLE doctors (
    id            SERIAL PRIMARY KEY,            -- 1, 2, 3... given by Postgres
    name          TEXT NOT NULL UNIQUE,
    specialty     TEXT NOT NULL,
    working_days  SMALLINT[] NOT NULL,           -- 1 = Monday ... 7 = Sunday
    day_start     TIME NOT NULL,                 -- clinic time, e.g. 09:00
    day_end       TIME NOT NULL,                 -- clinic time, e.g. 17:00
    CHECK (day_start < day_end),
    CHECK (working_days <@ ARRAY[1,2,3,4,5,6,7]::SMALLINT[])  -- only real weekdays
);

CREATE TABLE patients (
    id             SERIAL PRIMARY KEY,
    first_name     TEXT NOT NULL,
    last_name      TEXT NOT NULL,
    date_of_birth  DATE NOT NULL,
    phone          TEXT NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE appointments (
    id          SERIAL PRIMARY KEY,
    doctor_id   INTEGER NOT NULL REFERENCES doctors(id),   -- must be a real doctor
    patient_id  INTEGER NOT NULL REFERENCES patients(id),  -- must be a real patient
    -- WHEN, as one time range: [start, end). The "[" means the start is included
    -- and the ")" means the end isn't, so 10:00-10:30 and 10:30-11:00 touch
    -- without overlapping.
    during      TSTZRANGE NOT NULL,
    status      TEXT NOT NULL DEFAULT 'booked' CHECK (status IN ('booked', 'cancelled')),
    reason      TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (NOT isempty(during) AND lower_inc(during) AND NOT upper_inc(during)),

    -- THE RULE: two booked appointments for the same doctor can never overlap.
    -- Postgres enforces this itself on every insert and update, even when many
    -- bookings arrive at the same instant from different callers. The app can't
    -- forget it, and no timing trick can get around it.
    CONSTRAINT no_double_booking_doctor
        EXCLUDE USING gist (doctor_id WITH =, during WITH &&) WHERE (status = 'booked'),

    -- And a patient can't be in two appointments at once.
    CONSTRAINT no_double_booking_patient
        EXCLUDE USING gist (patient_id WITH =, during WITH &&) WHERE (status = 'booked')
);

-- Speeds up "what has this patient booked?" lookups.
CREATE INDEX appointments_patient_idx ON appointments (patient_id);
