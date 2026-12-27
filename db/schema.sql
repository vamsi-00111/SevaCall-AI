-- 1. Customers
CREATE TABLE IF NOT EXISTS customers (
    customer_id     SERIAL PRIMARY KEY,
    full_name       VARCHAR(120) NOT NULL,
    phone           VARCHAR(20)  NOT NULL UNIQUE,
    address         TEXT         NOT NULL,
    landmark        TEXT,
    preferred_lang  VARCHAR(10)  NOT NULL DEFAULT 'en' CHECK (preferred_lang IN ('en', 'hi')),
    do_not_call     BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- 2. Technicians
CREATE TABLE IF NOT EXISTS technicians (
    technician_id   SERIAL PRIMARY KEY,
    full_name       VARCHAR(120) NOT NULL,
    specialty       VARCHAR(80)  NOT NULL,
    phone           VARCHAR(20)  NOT NULL UNIQUE,
    is_active       BOOLEAN      NOT NULL DEFAULT TRUE
);

-- 3. Visits (initial bookings for tomorrow)
CREATE TABLE IF NOT EXISTS visits (
    visit_id        SERIAL PRIMARY KEY,
    customer_id     INT          NOT NULL REFERENCES customers(customer_id),
    technician_id   INT          REFERENCES technicians(technician_id),
    appliance       VARCHAR(80)  NOT NULL,
    issue_summary   TEXT,
    scheduled_date  DATE         NOT NULL,
    time_slot       VARCHAR(20)  NOT NULL, -- e.g. '09:00-11:00', '11:00-13:00', '14:00-16:00'
    status          VARCHAR(30)  NOT NULL DEFAULT 'pending'
                    CHECK (status IN (
                        'pending', 'confirmed', 'cancelled', 'reschedule_requested',
                        'no_answer', 'needs_human', 'urgent_handoff', 'dnd'
                    )),
    priority        VARCHAR(15)  NOT NULL DEFAULT 'normal'
                    CHECK (priority IN ('normal', 'high', 'urgent')),
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- 4. Waiting List
CREATE TABLE IF NOT EXISTS waiting_list (
    waitlist_id      SERIAL PRIMARY KEY,
    customer_id      INT          NOT NULL REFERENCES customers(customer_id),
    appliance        VARCHAR(80)  NOT NULL,
    issue_summary    TEXT,
    preferred_date   DATE         NOT NULL,
    preferred_slot   VARCHAR(20)  NOT NULL,
    status           VARCHAR(20)  NOT NULL DEFAULT 'waiting'
                     CHECK (status IN ('waiting', 'assigned', 'declined')),
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- 5. Call Responses (every DTMF key, no answer, invalid input, etc.)
CREATE TABLE IF NOT EXISTS call_responses (
    response_id      SERIAL PRIMARY KEY,
    visit_id         INT          NOT NULL REFERENCES visits(visit_id),
    customer_id      INT          NOT NULL REFERENCES customers(customer_id),
    dtmf_key         VARCHAR(10),          -- '1', '2', '3', '7', etc. (NULL for no answer)
    outcome          VARCHAR(30)  NOT NULL
                     CHECK (outcome IN (
                         'confirmed', 'cancelled', 'reschedule',
                         'invalid_key', 'no_answer', 'dnd', 'human_handoff'
                     )),
    reply_message    TEXT,
    raw_customer_msg TEXT,
    attempt_number   INT          NOT NULL DEFAULT 1,
    called_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- 6. Final Schedule (prevents double-booking the same technician slot)
CREATE TABLE IF NOT EXISTS final_schedule (
    schedule_id      SERIAL PRIMARY KEY,
    technician_id    INT          NOT NULL REFERENCES technicians(technician_id),
    visit_id         INT          REFERENCES visits(visit_id),
    waitlist_id      INT          REFERENCES waiting_list(waitlist_id),
    customer_id      INT          NOT NULL REFERENCES customers(customer_id),
    scheduled_date   DATE         NOT NULL,
    time_slot        VARCHAR(20)  NOT NULL,
    source           VARCHAR(20)  NOT NULL CHECK (source IN ('booked', 'waitlist_backfill')),
    decision_reason  TEXT         NOT NULL,
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),

    -- Guarantee the same technician cannot be booked twice in the same slot
    CONSTRAINT uq_technician_date_slot UNIQUE (technician_id, scheduled_date, time_slot),
    -- Ensure each entry originates from either a booked visit or a waitlist entry
    CONSTRAINT chk_schedule_origin CHECK (
        (visit_id IS NOT NULL AND waitlist_id IS NULL) OR
        (visit_id IS NULL AND waitlist_id IS NOT NULL)
    )
);

-- Helpful indexes for schedule lookups and reporting
CREATE INDEX IF NOT EXISTS idx_visits_date_status ON visits(scheduled_date, status);
CREATE INDEX IF NOT EXISTS idx_waitlist_date_status ON waiting_list(preferred_date, status);
CREATE INDEX IF NOT EXISTS idx_final_schedule_date ON final_schedule(scheduled_date);