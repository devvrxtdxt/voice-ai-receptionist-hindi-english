-- Stage 11: new patients can register themselves by phone.
--
-- THE RULE: no two patients may have the same first name, last name and date of
-- birth (ignoring capital letters and outer spaces). Those are exactly the three
-- details a caller proves their identity with, so two such patients could never be
-- told apart over the phone anyway. The database enforces it, so even two callers
-- registering the same person at the same instant can't create a duplicate.
CREATE UNIQUE INDEX patients_one_per_person
    ON patients (lower(btrim(first_name)), lower(btrim(last_name)), date_of_birth);
