# Primelectrics Website Webhook Receiver

An always-on Flask service that receives WPForms booking & enquiry submissions
from the website and writes them into your Railway MySQL database, matching
Stripe payments to bookings via the WPForms entry ID.

This runs **separately** from your desktop portal. The desktop app just reads
the `website_bookings` / `website_enquiries` tables like any other data.

---

## STEP 1 — Create the database tables

Open Railway → your MySQL service → **Data** tab → query box.
Run each statement in `schema.sql` **one at a time** (Railway runs one per execution).
This creates `counters`, `website_bookings`, and `website_enquiries`.

## STEP 2 — Deploy this folder to Railway

1. In Railway, click **New → Empty Service** (in the same project as your MySQL,
   so it can reach the database on the private network).
2. Connect this folder via GitHub, or use the Railway CLI:
   ```
   railway up
   ```
3. Railway auto-detects Python, installs `requirements.txt`, and runs the
   `Procfile` (gunicorn).

## STEP 3 — Set environment variables

In the new service → **Variables** tab, add:

| Variable          | Value                                                        |
|-------------------|--------------------------------------------------------------|
| `MYSQL_HOST`      | your Railway MySQL host (use the **private** host if same project) |
| `MYSQL_PORT`      | your MySQL port                                              |
| `MYSQL_USER`      | `root` (or your user)                                        |
| `MYSQL_PASSWORD`  | your MySQL password                                          |
| `MYSQL_DATABASE`  | `railway`                                                   |
| `WEBHOOK_SECRET`  | a long random string you generate (give the SAME value to the website) |
| `STRIPE_SECRET_KEY` | your Stripe secret key (same account the program uses)    |

**Tip:** if this service is in the same Railway project as the MySQL, use the
internal connection variables Railway exposes (e.g. `${{MySQL.MYSQL_URL}}` parts)
so traffic stays on the private network.

## STEP 4 — Get your public URL

Railway gives the service a public domain like:
```
https://primelectrics-webhook-production.up.railway.app
```
Under **Settings → Networking**, click **Generate Domain** if there isn't one.

## STEP 5 — Give the website team the details

- **Booking webhook URL:** `https://<your-domain>/webhook/booking`
- **Enquiry webhook URL:** `https://<your-domain>/webhook/enquiry`
- **Auth header:** `X-Webhook-Secret: <the WEBHOOK_SECRET value>`
- They should POST the submission as **JSON** including all form fields, the
  WPForms **entry ID**, and the form name.

## STEP 6 — Test

```
curl https://<your-domain>/health
```
should return `{"status":"ok",...}`.

A test booking POST:
```
curl -X POST https://<your-domain>/webhook/booking \
  -H "Content-Type: application/json" \
  -H "X-Webhook-Secret: <your secret>" \
  -d '{"entry_id":"123","service_type":"EICR","cert_name":"Test",
       "quantity":"3 Bed","address_line1":"1 Test St","postcode":"SW1A 1AA",
       "email":"test@example.com","price":"149"}'
```
You should get back `{"status":"ok","ref":"PWB00001",...}` and see the row in
`website_bookings`.

---

## How payment matching works

1. Customer pays on the website (Stripe charges them) — the WPForms entry ID is
   written into the Stripe payment metadata (`wpforms_entry_id`).
2. WPForms fires the webhook to this service with the same entry ID.
3. This service generates `PWB00001`, then searches Stripe for the payment whose
   `metadata.wpforms_entry_id` matches — exact match.
4. If no metadata match (e.g. on a lower WPForms tier), it falls back to matching
   by customer email.
5. Payment status, amount, Stripe ID, and card last-4 are stored on the booking row.
