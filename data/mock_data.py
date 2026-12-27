import sys
from datetime import date, timedelta

from db.postgres import close_pool, get_cursor, init_db

TOMORROW = date.today() + timedelta(days=1)

# Matches `technicians`: (full_name, specialty, phone, is_active)
TECHNICIANS = [
    ("Rajesh Kumar", "AC & Cooling", "+919000000101", True),
    ("Vikram Singh", "Washing Machine & Fridge", "+919000000102", True),
    ("Anil Sharma", "Kitchen Appliances & Microwave", "+919000000103", True),
]

# Matches `customers`: (full_name, phone, address, landmark, preferred_lang, do_not_call)
CUSTOMERS = [
    # --- 10 Booked Visit Customers ---
    ("Vamsi", "+919381290941", "Flat 302, Green Valley Apts, Indiranagar", "Near Metro Station", "en", False),
    ("Jagadheesh", "+919392691550", "12, Lotus Lane, Koramangala", "Opposite City Hospital", "en", False),
    ("Harsha", "+919493167243", "B-14, Shanti Nagar Society", "Behind SBI Bank", "hi", False),
    ("Neha Gupta", "+919000001004", "45, Park View Road, HSR Layout", "Near BDA Complex", "hi", False),
    ("Rohan Mehta", "+919000001005", "Flat 105, Sunrise Residency, Whitefield", "Next to Big Bazaar", "en", False),
    ("Kavita Reddy", "+919000001006", "88, Lakeview Enclave, Bellandur", "Near EcoSpace Gate 2", "en", False),
    ("Deepak Joshi", "+919000001007", "23, Shivaji Marg, Jayanagar", "Opposite Hanuman Mandir", "hi", False),
    ("Sunita Devi", "+919000001008", "Plot 7, Laxmi Vihar, BTM Layout", "Near Water Tank", "hi", False),
    ("Arjun Rao", "+919000001009", "Flat 504, Oakwood Towers, JP Nagar", "Above HDFC Bank", "en", False),
    ("Meera Iyer", "+919000001010", "19, Rose Garden Colony, Marathahalli", "Near Overbridge", "en", False),
    # --- 4 Waiting List Customers ---
    ("Karan Malhotra", "+919000002001", "101, Silver Heights, MG Road", "Near Trinity Circle", "en", False),
    ("Pooja Sharma", "+919000002002", "56, Gandhi Nagar, Malleshwaram", "Opposite Bus Stand", "hi", False),
    ("Nikhil Das", "+919000002003", "Flat 201, Palm Meadows, Sarjapur", "Near Wipro Gate", "en", False),
    ("Rekha Verma", "+919000002004", "34, Subhash Colony, Rajajinagar", "Behind Orion Mall", "hi", False),
]

# Matches `visits`: (customer_phone, technician_phone, appliance, issue_summary, time_slot, status, priority)
# `customer_phone` and `technician_phone` are resolved to `customer_id` and `technician_id` during insert.
VISITS = [
    ("+919381290941", "+919000000101", "Split AC", "AC not cooling properly", "09:00-11:00", "pending", "normal"),
    ("+919392691550", "+919000000101", "Window AC", "Water leaking indoors", "11:00-13:00", "pending", "normal"),
    ("+919493167243", "+919000000101", "Split AC", "Remote sensor not responding", "14:00-16:00", "pending", "normal"),
    ("+919000001004", "+919000000102", "Washing Machine", "Drum not spinning", "09:00-11:00", "pending", "normal"),
    ("+919000001005", "+919000000102", "Refrigerator", "Freezer frosting excessively", "11:00-13:00", "pending", "normal"),
    ("+919000001006", "+919000000102", "Washing Machine", "Loud banging noise on rinse", "14:00-16:00", "pending", "normal"),
    ("+919000001007", "+919000000103", "Microwave", "Heating stopped suddenly", "09:00-11:00", "pending", "normal"),
    ("+919000001008", "+919000000103", "Chimney", "Suction very weak", "11:00-13:00", "pending", "normal"),
    ("+919000001009", "+919000000103", "Water Purifier", "Filter indicator blinking red", "14:00-16:00", "pending", "normal"),
    ("+919000001010", "+919000000101", "Split AC", "Annual servicing & gas check", "16:00-18:00", "pending", "normal"),
]

# Matches `waiting_list`: (customer_phone, appliance, issue_summary, preferred_slot, status)
# `customer_phone` is resolved to `customer_id` during insert.
WAITLIST = [
    ("+919000002001", "Split AC", "Strange rattling sound from outdoor unit", "09:00-11:00", "waiting"),
    ("+919000002002", "Washing Machine", "Water not draining out", "11:00-13:00", "waiting"),
    ("+919000002003", "Refrigerator", "Cooling weak in lower compartment", "14:00-16:00", "waiting"),
    ("+919000002004", "Microwave", "Turntable not rotating", "09:00-11:00", "waiting"),
]


def seed_mock_data(reset: bool = False) -> None:
    """Populate PostgreSQL with 3 technicians, 10 visits, and 4 waitlist entries."""
    init_db()

    with get_cursor() as cur:
        if reset:
            cur.execute(
                """
                TRUNCATE TABLE
                    final_schedule,
                    call_responses,
                    waiting_list,
                    visits,
                    technicians,
                    customers
                RESTART IDENTITY CASCADE;
                """
            )
            print("Cleared existing tables for a fresh seed.")

        # 1. Insert Technicians
        tech_ids: dict[str, int] = {}
        for full_name, specialty, phone, is_active in TECHNICIANS:
            cur.execute(
                """
                INSERT INTO technicians (full_name, specialty, phone, is_active)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (phone) DO UPDATE SET
                    full_name = EXCLUDED.full_name,
                    specialty = EXCLUDED.specialty,
                    is_active = EXCLUDED.is_active
                RETURNING technician_id;
                """,
                (full_name, specialty, phone, is_active),
            )
            tech_ids[phone] = cur.fetchone()["technician_id"]

        # 2. Insert Customers
        cust_ids: dict[str, int] = {}
        for full_name, phone, address, landmark, preferred_lang, do_not_call in CUSTOMERS:
            cur.execute(
                """
                INSERT INTO customers (
                    full_name, phone, address, landmark, preferred_lang, do_not_call
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (phone) DO UPDATE SET
                    full_name = EXCLUDED.full_name,
                    address = EXCLUDED.address,
                    landmark = EXCLUDED.landmark,
                    preferred_lang = EXCLUDED.preferred_lang,
                    do_not_call = EXCLUDED.do_not_call
                RETURNING customer_id;
                """,
                (full_name, phone, address, landmark, preferred_lang, do_not_call),
            )
            cust_ids[phone] = cur.fetchone()["customer_id"]

        # 3. Insert Visits (skip if already seeded for tomorrow unless --reset was passed)
        cur.execute("SELECT COUNT(*) AS cnt FROM visits WHERE scheduled_date = %s;", (TOMORROW,))
        if cur.fetchone()["cnt"] == 0:
            for cust_phone, tech_phone, appliance, issue_summary, time_slot, status, priority in VISITS:
                cur.execute(
                    """
                    INSERT INTO visits (
                        customer_id, technician_id, appliance, issue_summary,
                        scheduled_date, time_slot, status, priority
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
                    """,
                    (
                        cust_ids[cust_phone],
                        tech_ids[tech_phone],
                        appliance,
                        issue_summary,
                        TOMORROW,
                        time_slot,
                        status,
                        priority,
                    ),
                )

        # 4. Insert Waiting List (skip if already seeded for tomorrow unless --reset was passed)
        cur.execute("SELECT COUNT(*) AS cnt FROM waiting_list WHERE preferred_date = %s;", (TOMORROW,))
        if cur.fetchone()["cnt"] == 0:
            for cust_phone, appliance, issue_summary, preferred_slot, status in WAITLIST:
                cur.execute(
                    """
                    INSERT INTO waiting_list (
                        customer_id, appliance, issue_summary,
                        preferred_date, preferred_slot, status
                    )
                    VALUES (%s, %s, %s, %s, %s, %s);
                    """,
                    (
                        cust_ids[cust_phone],
                        appliance,
                        issue_summary,
                        TOMORROW,
                        preferred_slot,
                        status,
                    ),
                )

        # Print verification counts
        cur.execute("SELECT COUNT(*) AS cnt FROM technicians;")
        n_techs = cur.fetchone()["cnt"]
        cur.execute("SELECT COUNT(*) AS cnt FROM visits WHERE scheduled_date = %s;", (TOMORROW,))
        n_visits = cur.fetchone()["cnt"]
        cur.execute("SELECT COUNT(*) AS cnt FROM waiting_list WHERE preferred_date = %s;", (TOMORROW,))
        n_waitlist = cur.fetchone()["cnt"]

    print(f"Seed complete for {TOMORROW}: {n_techs} technicians, {n_visits} visits, {n_waitlist} waitlist entries.")


if __name__ == "__main__":
    should_reset = "--reset" in sys.argv
    try:
        seed_mock_data(reset=should_reset)
    finally:
        close_pool()