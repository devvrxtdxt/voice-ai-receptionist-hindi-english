-- Migration 003: phone calls (to remember who has proved who they are) and an audit log.

-- One row per phone call. Its random id is the "call token": the voice bot holds
-- it and sends it with every request, like a visitor badge that's only good for
-- this one call. Proving your identity is remembered HERE, on the server, for
-- this call only. Not forever, and not in the bot or the LLM.
CREATE TABLE calls (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),  -- random: impossible to guess
    started_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at         TIMESTAMPTZ,
    patient_id       INTEGER REFERENCES patients(id),   -- filled in once the caller proves who they are
    failed_attempts  INTEGER NOT NULL DEFAULT 0          -- wrong name/birth date guesses on this call
);

-- Every attempt to see or change patient data, whether it went through or not.
CREATE TABLE audit_log (
    id          BIGSERIAL PRIMARY KEY,
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    call_id     UUID REFERENCES calls(id),
    patient_id  INTEGER REFERENCES patients(id),
    action      TEXT NOT NULL,       -- e.g. verify_identity, book_appointment
    allowed     BOOLEAN NOT NULL,    -- did it go through?
    details     JSONB NOT NULL DEFAULT '{}'  -- what happened (never birth dates)
);
CREATE INDEX audit_log_patient_idx ON audit_log (patient_id, at);

-- An audit log is only trustworthy if history can't be rewritten: rows can be
-- added, but never changed or deleted.
CREATE FUNCTION audit_log_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'The audit log can only be added to, never changed or deleted';
END;
$$;

CREATE TRIGGER audit_log_no_changes
    BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_append_only();
