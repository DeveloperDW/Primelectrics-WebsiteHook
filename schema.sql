-- ════════════════════════════════════════════════════════════════════════
--  Primelectrics — Website Integration Schema
--  Run each statement ONE AT A TIME in the Railway MySQL "Data" query box.
--  These tables are kept SEPARATE from the internal `bookings` table.
-- ════════════════════════════════════════════════════════════════════════

-- ── 1. Counters table — generates sequential prefixed IDs ───────────────
CREATE TABLE IF NOT EXISTS counters (
    prefix  VARCHAR(8) PRIMARY KEY,
    last_no INT NOT NULL DEFAULT 0
);

-- ── 2. Seed the two counters (PWB = bookings, PWE = enquiries) ──────────
INSERT INTO counters (prefix, last_no) VALUES ('PWB', 0)
    ON DUPLICATE KEY UPDATE prefix = prefix;

INSERT INTO counters (prefix, last_no) VALUES ('PWE', 0)
    ON DUPLICATE KEY UPDATE prefix = prefix;

-- ── 3. Website bookings ─────────────────────────────────────────────────
--  One table for ALL booking forms. service_type identifies which form,
--  quantity stores the varying selector (e.g. "5 Bed", "10-20 Items").
--  New forms in future need NO schema change.
CREATE TABLE IF NOT EXISTS website_bookings (
    id              INT AUTO_INCREMENT PRIMARY KEY,
    ref             VARCHAR(16) UNIQUE,            -- PWB00001
    wpforms_entry_id VARCHAR(32),                  -- bridge to Stripe payment
    form_name       VARCHAR(120),                  -- which form submitted
    service_type    VARCHAR(20),                   -- EICR / PAT / FSC / EML / ECO
    cert_name       VARCHAR(160),                  -- "Name of Certificate"
    quantity        VARCHAR(80),                   -- "5 Bed" / "10-20 Items" etc.
    address_line1   VARCHAR(200),
    address_line2   VARCHAR(200),
    city            VARCHAR(120),
    area            VARCHAR(120),
    postcode        VARCHAR(20),
    email           VARCHAR(160),
    phone           VARCHAR(40),
    notes           TEXT,
    coupon          VARCHAR(60),
    appointment_date VARCHAR(40),
    appointment_time VARCHAR(40),
    price_quoted    DECIMAL(10,2),                 -- form price (ex VAT)

    -- Payment fields (matched from Stripe)
    payment_status  VARCHAR(20) DEFAULT 'pending', -- pending/succeeded/failed
    stripe_payment_id VARCHAR(64),
    amount_paid     DECIMAL(10,2),
    currency        VARCHAR(8),
    card_last4      VARCHAR(4),
    paid_at         DATETIME NULL,

    raw_payload     JSON,                          -- full webhook for audit
    created_at      DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_entry (wpforms_entry_id),
    INDEX idx_email (email)
);

-- ── 4. Website enquiries ────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS website_enquiries (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    ref           VARCHAR(16) UNIQUE,              -- PWE00001
    wpforms_entry_id VARCHAR(32),
    booking_no    VARCHAR(40),                     -- optional, if applicable
    full_name     VARCHAR(160),
    company_name  VARCHAR(160),
    email         VARCHAR(160),
    telephone     VARCHAR(40),
    category      VARCHAR(60),                     -- Domestic/Commercial/Complaint/etc.
    address       VARCHAR(300),
    description   TEXT,
    raw_payload   JSON,
    created_at    DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_email (email)
);
