# Review notes

## Changes made

- Replaced fixed demo phone numbers with unique randomized placeholders using the deliberately non-routable `+91000` prefix.
- Removed the hardcoded phone-number default from the frontend and replaced example phone placeholders with generic guidance.
- Prevented demo donor and demo blood-bank contacts from opening call or WhatsApp actions in the UI; added a backend guard for demo donor contact attempts.
- Disabled automatic demo-data seeding and demo-seeding endpoints in production.
- Fixed the WhatsApp popup flow by opening the tab synchronously from the click handler before awaiting the API request.
- Added regression tests for randomized demo phone placeholders, blocked demo contact attempts, and production demo-endpoint protection.

## Verification

- Python compilation: passed.
- JavaScript syntax check (`node --check frontend/app.js`): passed.
- Full pytest suite: not run successfully in this environment because required packages are not installed and package-index access is unavailable. Install `requirements.txt` and run `pytest -v` locally.
