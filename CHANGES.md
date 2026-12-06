# Changes in this revision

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
