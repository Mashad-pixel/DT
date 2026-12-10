# Current revision

## Bug fixes from review
- A cancelled recurring plan can no longer be resumed. Create a new plan instead.
- The stored end date of a recurring plan is now the date of its last session, so it always matches the number of sessions.
- Needed-by times in the past are rejected, and so are times more than a year ahead. This applies to hospital requests and emergency requests.
- A recurring plan's first session cannot be on a past date (India time).
- Removed a leftover unused variable from the emergency handler and a hidden fallback rating (4.8) from the review form.
- Moved time helpers to `app/timeutil.py` to avoid a circular import between schemas and services.

## Vitalink: name, interface and safety update
- **Name.** The product is now called Vitalink everywhere: interface, emails and WhatsApp messages, documentation and tests. Earlier files used two spellings (Redoin and Redobin). Check the name for trademark conflicts before launch.
- **Patient details are never guessed.** Emergency requests require the patient's blood group, age and gender, entered on the form. The profile returns unknown details as empty, not as invented values. Donor registration requires a blood group and gender.
- **Clearer interface.** A new design layer (`frontend/design.css`) improves colours, typography, buttons, forms, cards, dialogs, notifications and focus indicators, and supports dark mode and reduced motion. Confirm and reject-reason actions use on-page dialogs instead of browser pop-ups.
- **Trust statements** on the entry screen are backed by the rules the code enforces.

## Needed-by time, source preference, proof of need, recurring needs (2026-12-08)
- **Needed-by time.** Emergency and hospital requests take a needed-by time (within 6 hours, tomorrow at 9 AM, or a chosen date and time). Donors are judged eligible on the day the blood is needed, not only today.
- **Source preference.** Each request is "Blood bank or donors", "Blood bank only" or "Donors only". Blood bank only requests alert no donors and show "Routed to Blood Bank".
- **Proof of need.** Requesters and hospitals can upload a PDF, JPG or PNG (up to 5 MB) such as a prescription, referral letter or bill. The file type and signature are checked, and the file is stored privately. Administrators verify or reject it. Rejecting closes the request and withdraws it from notified donors. Verified proof cannot be replaced by the uploader.
- **Recurring need plans.** A hospital can plan units per session, a repeat interval in days, and a number of sessions or an end date. Sessions are created about 7 days before each date, and donors are alerted only then. Plans can be paused, resumed or cancelled. Cancelling closes the open sessions.
- **Fixes.** Seeded demo requests now update database rows instead of schema objects. The demo request count in the hub test matches the seeded records (6 open, 2 historical fulfilled, 2 batch). Root-level duplicate files were moved to `legacy/` because the root `platform.py` shadowed Python's standard `platform` module and broke pytest. `pytest.ini` limits test discovery to `tests/`.
- **Dependencies.** `python-multipart` is added for file uploads.
- New endpoints are listed under `/api/needs` in the API reference. New settings: `PROOF_STORAGE_DIR` and `PROOF_MAX_BYTES`.

## Demo database
- `data/blood_donor_match.db` is included with the demo dataset already loaded (6 hospitals, 36 donors, 6 requests, demo accounts). It was generated from this code and contains no real phone numbers or sessions. Git ignores `*.db` files by default, so use `git add -f data/blood_donor_match.db` if you commit it.

## Donor checklist and WhatsApp test number
- New "Donation Checklist" tab on the Donate Blood screen: what to bring, what to check before you go, what to do on the day and after donating. Ticks are saved on the device. A printable copy is in `docs/DONOR_CHECKLIST.md`.
- The WhatsApp test number is no longer hardcoded in `seed.py`. It is set with `DEMO_TEST_PHONE` in the local `.env` and assigned to the demo donor only. Invalid values stop startup with a clear message.

## Demo data
- Demo data is controlled by one setting, `ENABLE_DEMO_DATA`. It is on for local development and off in production unless set to `true`.
- The dataset loads synchronously at startup, before the first request. Previously it loaded in a background thread and only when there were no users at all, so a single real signup blocked the demo.
- `POST /api/hub/generate-demo` now honours the setting. Previously `ENABLE_DEMO_DATA=false` had no effect because the site called this endpoint on every page load.
- New `GET /demo/status` endpoint. The sign-in screen shows the demo accounts as one-click buttons, and the "Load Demo Donors" menu item is hidden when demo data is off.

## Security fixes
- Public "Ask for blood" can no longer move an existing hospital's stored coordinates by typing its name.
- Hospitals created by the public website and emergency forms are no longer marked verified, so they no longer appear as verified blood banks.
- Only the requester, the posting hospital, or an administrator can review a donor, and only donors who responded to one of their requests. Previously any signed-in account could rewrite any donor's rating.
- `POST /api/platform/forgot-password` returns the reset token only outside production. On a public server it would have let anyone reset anyone's password.
- The public donor directories still require administrator access. Bank search and the issues list now work for any signed-in user in production, where they previously returned 403.

## Eligibility enforcement
- Contacting a donor by WhatsApp, or the website's emergency contact, is refused for a donor who is deferred, too recently donated, or committed within the last 24 hours. Previously only the interface hid these donors.
- A donor's Accept (website, dashboard, or WhatsApp) is refused if they are no longer eligible or are committed within the last 24 hours.

## Interface
- Sign-in no longer requires location permission. A refused location only limits nearby results, and the "location required" screen is shown only during sign-up.
- "Find Compatible Donors" and the post-submit donor search use the request's location for that search only. They no longer overwrite the user's own saved location.

## Data
- Phone numbers entered on the website are stored in the same `+91` form as app sign-up, so one person cannot end up with two accounts.
- Traffic-hour estimates use IST (UTC+5:30) rather than UTC+5.

# Previous revision

## Security fixes
- Accounts created automatically by the website and platform routes (donor sign-up from the website, emergency requesters, auto-created blood banks) no longer get the public demo password. They receive an unusable random hash.
- Donors can only accept or decline a request they were invited to. Previously the dashboard and website routes created a response for any donor who called them.
- The public emergency route can no longer change a real hospital's stored coordinates.
- Opening a donor link no longer accepts or declines the request automatically.

## WhatsApp
- Accept and Reject are now tappable buttons inside WhatsApp, sent through the WhatsApp Business Cloud API, when the API is configured. Taps are recorded without opening the website.
- Button payloads are signed. Webhook events are verified with Meta's signature.
- Without the Cloud API the app returns a plain chat link. The message no longer contains website links.

## Interface
- Refined visual finish: soft blood-red background light, frosted navigation bar, heartbeat logo and banner line, breathing emergency card, gentle view and modal transitions, press feedback on buttons, visible keyboard focus.
- Motion respects the system "reduce motion" setting.

## Documentation
- README and `.env.example` describe the WhatsApp setup and the corrected token lifetime (48 hours by default).
