r"""
Database chores from the command line.

How to run (from the My-Project folder, with the database running):
    .venv\Scripts\python -m clinic.manage migrate       # create or update the tables
    .venv\Scripts\python -m clinic.manage seed          # add the sample doctors and patients
    .venv\Scripts\python -m clinic.manage show          # print what's in the database
    .venv\Scripts\python -m clinic.manage reset --yes   # DELETE everything, then migrate and seed

("-m clinic.manage" runs this file as part of the clinic package, so its imports work.)
"""

import argparse

from clinic.booking import list_doctors
from clinic.db import clinic_timezone, connect, migrate
from clinic.scheduling import clock
from clinic.seed import seed

DAY_NAMES = {1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri", 6: "Sat", 7: "Sun"}


def show(conn) -> None:
    tz = clinic_timezone(conn)
    print(f"Clinic time zone: {tz}\n\nDoctors:")
    for d in list_doctors(conn):
        days = ", ".join(DAY_NAMES[n] for n in d.working_days)
        print(f"  #{d.id} {d.name} ({d.specialty}): {days}, {clock(d.day_start)}-{clock(d.day_end)}")
    print("\nPatients:")
    for row in conn.execute("SELECT id, first_name, last_name, date_of_birth, phone FROM patients ORDER BY id"):
        print(f"  #{row[0]} {row[1]} {row[2]}, born {row[3]:%B %d, %Y}, phone {row[4]}")
    print("\nAppointments:")
    rows = conn.execute(
        """SELECT a.id, a.status, lower(a.during), d.name, p.first_name || ' ' || p.last_name, a.reason
           FROM appointments a JOIN doctors d ON d.id = a.doctor_id JOIN patients p ON p.id = a.patient_id
           ORDER BY lower(a.during)"""
    ).fetchall()
    for id_, status, start, doctor, patient, reason in rows:
        local = start.astimezone(tz)
        print(f"  #{id_} [{status}] {local:%a %b %d} {clock(local)}: {patient} with {doctor} ({reason})")
    if not rows:
        print("  (none)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Database chores.")
    parser.add_argument("command", choices=["migrate", "seed", "show", "reset"])
    parser.add_argument("--yes", action="store_true", help="confirm reset (it deletes all data)")
    args = parser.parse_args()

    with connect() as conn:
        conn.autocommit = True
        if args.command == "reset":
            if not args.yes:
                raise SystemExit("reset DELETES every appointment, patient and doctor. Add --yes to confirm.")
            conn.execute("DROP SCHEMA public CASCADE")
            conn.execute("CREATE SCHEMA public")
            print("Deleted everything.")
        if args.command in ("migrate", "reset"):
            ran = migrate(conn)
            print(f"Ran migrations: {', '.join(ran) if ran else 'none needed (already up to date)'}")
        if args.command in ("seed", "reset"):
            print("Added sample data." if seed(conn) else "Sample data was already there.")
        if args.command == "show":
            show(conn)


if __name__ == "__main__":
    main()
