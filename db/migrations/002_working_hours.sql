-- Migration 002: booked appointments must be inside the doctor's working hours.
--
-- A CHECK rule can only look at its own row, and working hours live in the
-- doctors table. So this is a TRIGGER: a function Postgres runs automatically
-- before every insert or update of an appointment.
--
-- Times are converted to CLINIC time first. (The original project compared them
-- in UTC, so "9 to 5" really meant 2:30 PM to 10:30 PM in India.)

CREATE FUNCTION check_working_hours() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    doc          doctors%ROWTYPE;
    local_start  TIMESTAMP := lower(NEW.during) AT TIME ZONE clinic_timezone();
    local_end    TIMESTAMP := upper(NEW.during) AT TIME ZONE clinic_timezone();
BEGIN
    SELECT * INTO doc FROM doctors WHERE id = NEW.doctor_id;

    IF NOT (EXTRACT(ISODOW FROM local_start)::SMALLINT = ANY (doc.working_days)) THEN
        RAISE EXCEPTION '% does not work on %s', doc.name, to_char(local_start, 'FMDay')
            USING ERRCODE = 'check_violation';
    END IF;

    IF local_start::DATE <> local_end::DATE
       OR local_start::TIME < doc.day_start
       OR local_end::TIME > doc.day_end THEN
        -- (to_char formats timestamps, so the times are put on a dummy date first)
        RAISE EXCEPTION '% works from % to %', doc.name,
            to_char(DATE '2000-01-01' + doc.day_start, 'FMHH12:MI AM'),
            to_char(DATE '2000-01-01' + doc.day_end, 'FMHH12:MI AM')
            USING ERRCODE = 'check_violation';
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER appointments_working_hours
    BEFORE INSERT OR UPDATE ON appointments
    FOR EACH ROW
    WHEN (NEW.status = 'booked')   -- cancelling never needs this check
    EXECUTE FUNCTION check_working_hours();
