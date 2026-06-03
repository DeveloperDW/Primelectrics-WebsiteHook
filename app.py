"""
════════════════════════════════════════════════════════════════════════════
 Primelectrics — Website Webhook Receiver
 Always-on Flask service deployed to Railway. Receives WPForms submissions
 (bookings + enquiries), generates sequential PWB/PWE references, stores them
 in MySQL, and matches Stripe payments to bookings via the WPForms entry ID.

 Endpoints:
   POST /webhook/booking    — a booking form submission
   POST /webhook/enquiry    — an enquiry form submission
   GET  /health             — simple uptime check

 Auth: every webhook request must send header  X-Webhook-Secret: <WEBHOOK_SECRET>
════════════════════════════════════════════════════════════════════════════
"""
import os
import json
import datetime
import mysql.connector
from mysql.connector import pooling
from flask import Flask, request, jsonify

# ── Configuration (all from Railway environment variables) ──────────────────
MYSQL_HOST     = os.environ["MYSQL_HOST"]
MYSQL_PORT     = int(os.environ.get("MYSQL_PORT", 3306))
MYSQL_USER     = os.environ["MYSQL_USER"]
MYSQL_PASSWORD = os.environ["MYSQL_PASSWORD"]
MYSQL_DATABASE = os.environ["MYSQL_DATABASE"]
WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"]          # shared secret with the website
STRIPE_SECRET  = os.environ.get("STRIPE_SECRET_KEY", "")  # same account as the program

app = Flask(__name__)

_pool = pooling.MySQLConnectionPool(
    pool_name="pwb_webhook", pool_size=5,
    host=MYSQL_HOST, port=MYSQL_PORT, user=MYSQL_USER,
    password=MYSQL_PASSWORD, database=MYSQL_DATABASE,
)

def get_conn():
    return _pool.get_connection()


# ── Helpers ─────────────────────────────────────────────────────────────────
def _check_auth():
    """Reject any request that doesn't carry the correct shared secret."""
    return request.headers.get("X-Webhook-Secret", "") == WEBHOOK_SECRET


def _next_ref(cur, prefix):
    """Atomically increment the counter and return e.g. 'PWB00001'."""
    cur.execute(
        "UPDATE counters SET last_no = last_no + 1 WHERE prefix = %s", (prefix,))
    cur.execute("SELECT last_no FROM counters WHERE prefix = %s", (prefix,))
    n = cur.fetchone()[0]
    return f"{prefix}{n:05d}"


def _g(data, *keys, default=""):
    """Get the first present key from the payload (forms vary in field naming)."""
    for k in keys:
        if k in data and data[k] not in (None, ""):
            return data[k]
        # case-insensitive fallback
        for dk in data:
            if dk.lower() == k.lower() and data[dk] not in (None, ""):
                return data[dk]
    return default


# ── Stripe payment matching ──────────────────────────────────────────────────
def _match_stripe_payment(entry_id, email, amount):
    """Find the Stripe payment for this booking.
    Primary key: metadata.wpforms_entry_id == entry_id (exact).
    Fallback: most recent payment matching email (+ amount if available).
    Returns a dict of payment fields or None.
    """
    if not STRIPE_SECRET:
        return None
    try:
        import stripe
        stripe.api_key = STRIPE_SECRET

        # ── Primary: search by metadata entry ID ──
        if entry_id:
            try:
                res = stripe.PaymentIntent.search(
                    query=f"metadata['wpforms_entry_id']:'{entry_id}'", limit=1)
                if res.data:
                    return _stripe_to_fields(res.data[0])
            except Exception:
                pass
            # Charges also carry metadata
            try:
                res = stripe.Charge.search(
                    query=f"metadata['wpforms_entry_id']:'{entry_id}'", limit=1)
                if res.data:
                    return _charge_to_fields(res.data[0])
            except Exception:
                pass

        # ── Fallback: by email, most recent ──
        if email:
            charges = stripe.Charge.list(limit=10)
            for ch in charges.auto_paging_iter():
                if (ch.get("billing_details", {}) or {}).get("email", "").lower() == email.lower():
                    return _charge_to_fields(ch)
                if ch.get("receipt_email", "") and ch["receipt_email"].lower() == email.lower():
                    return _charge_to_fields(ch)
    except Exception as e:
        app.logger.warning(f"Stripe match failed: {e}")
    return None


def _stripe_to_fields(pi):
    """Convert a PaymentIntent to our stored fields."""
    charge = None
    if pi.get("latest_charge"):
        try:
            import stripe
            charge = stripe.Charge.retrieve(pi["latest_charge"])
        except Exception:
            pass
    last4 = ""
    if charge and charge.get("payment_method_details", {}).get("card"):
        last4 = charge["payment_method_details"]["card"].get("last4", "")
    return {
        "payment_status": "succeeded" if pi.get("status") == "succeeded" else pi.get("status", "pending"),
        "stripe_payment_id": pi.get("id", ""),
        "amount_paid": (pi.get("amount", 0) or 0) / 100.0,
        "currency": pi.get("currency", "gbp"),
        "card_last4": last4,
        "paid_at": datetime.datetime.utcnow(),
    }


def _charge_to_fields(ch):
    card = (ch.get("payment_method_details", {}) or {}).get("card", {}) or {}
    return {
        "payment_status": "succeeded" if ch.get("paid") else (ch.get("status") or "pending"),
        "stripe_payment_id": ch.get("id", ""),
        "amount_paid": (ch.get("amount", 0) or 0) / 100.0,
        "currency": ch.get("currency", "gbp"),
        "card_last4": card.get("last4", ""),
        "paid_at": datetime.datetime.utcnow(),
    }


# ── Routes ────────────────────────────────────────────────────────────────────
@app.route("/health")
def health():
    return jsonify({"status": "ok", "service": "primelectrics-webhook"})


@app.route("/webhook/booking", methods=["POST"])
def webhook_booking():
    if not _check_auth():
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(silent=True) or {}

    entry_id = str(_g(data, "entry_id", "wpforms_entry_id", "entryId"))
    email    = _g(data, "email", "Email Address", "email_address")
    price    = _g(data, "price", "amount", "total", default=0)
    try:
        price = float(str(price).replace("£", "").replace(",", "") or 0)
    except Exception:
        price = 0

    conn = get_conn()
    cur  = conn.cursor()
    try:
        ref = _next_ref(cur, "PWB")

        # Try to match the Stripe payment now (won't block long)
        pay = _match_stripe_payment(entry_id, email, price) or {}

        cur.execute("""
            INSERT INTO website_bookings
              (ref, wpforms_entry_id, form_name, service_type, cert_name, quantity,
               address_line1, address_line2, city, area, postcode,
               email, phone, notes, coupon, appointment_date, appointment_time,
               price_quoted, payment_status, stripe_payment_id, amount_paid,
               currency, card_last4, paid_at, raw_payload)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (
            ref, entry_id,
            _g(data, "form_name", "form", "form_title"),
            _g(data, "service_type", "service"),
            _g(data, "cert_name", "Name of Certificate", "name_of_certificate"),
            _g(data, "quantity", "property_size", "number_of_items",
                     "number_of_fire_alarms", "number_of_lights", "timeframe"),
            _g(data, "address_line1", "Address Line 1", "address_1"),
            _g(data, "address_line2", "Address Line 2", "address_2"),
            _g(data, "city", "City"),
            _g(data, "area", "Area"),
            _g(data, "postcode", "Postcode", "postal_code"),
            email,
            _g(data, "phone", "Site Contact Number", "telephone"),
            _g(data, "notes", "Additional Notes", "describe_your_issue"),
            _g(data, "coupon", "Coupon", "discount_code"),
            _g(data, "appointment_date", "Appointment Date"),
            _g(data, "appointment_time", "Appointment Time"),
            price,
            pay.get("payment_status", "pending"),
            pay.get("stripe_payment_id"),
            pay.get("amount_paid"),
            pay.get("currency"),
            pay.get("card_last4"),
            pay.get("paid_at"),
            json.dumps(data),
        ))
        conn.commit()
        return jsonify({"status": "ok", "ref": ref,
                        "payment_matched": bool(pay.get("stripe_payment_id"))}), 201
    except Exception as e:
        conn.rollback()
        app.logger.error(f"booking insert failed: {e}")
        return jsonify({"error": str(e)}), 500
    finally:
        cur.close()
        conn.close()


@app.route("/webhook/enquiry", methods=["POST"])
def webhook_enquiry():
    if not _check_auth():
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(silent=True) or {}

    conn = get_conn()
    cur  = conn.cursor()
    try:
        ref = _next_ref(cur, "PWE")
        cur.execute("""
            INSERT INTO website_enquiries
              (ref, wpforms_entry_id, booking_no, full_name, company_name,
               email, telephone, category, address, description, raw_payload)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (
            ref,
            str(_g(data, "entry_id", "wpforms_entry_id")),
            _g(data, "booking_no", "Booking No", "booking_number"),
            _g(data, "full_name", "Full Name", "name"),
            _g(data, "company_name", "Company Name"),
            _g(data, "email", "Email Address"),
            _g(data, "telephone", "Telephone Number", "phone"),
            _g(data, "category", "Category", "catagory"),
            _g(data, "address", "Address"),
            _g(data, "description", "Description"),
            json.dumps(data),
        ))
        conn.commit()
        return jsonify({"status": "ok", "ref": ref}), 201
    except Exception as e:
        conn.rollback()
        app.logger.error(f"enquiry insert failed: {e}")
        return jsonify({"error": str(e)}), 500
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)
