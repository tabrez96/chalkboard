---
id: S01
name: Sign in
purpose: Sign in to the teacher's account
size: 1280x800
---

## Content and actions
- Left: brand panel (logo, one-line promise, a sample of cited sentences, "Free and invite-only. No cloud AI."). The same panel is used on S10, S11 and S12.
- Right: email, password, **Sign in** (goes to S06 Today of the last subject, or S02 if there is none).
- **Forgot password?** link on the Password label line, right-aligned; goes to S11 with the typed email filled in.
- Below the button: "Chalkboard is invite-only. New here? See how it works" (links to S09). There is no sign-up link or form: accounts are created only from an invite (S10).

## States
- Main: `screen.html`.
- Wrong email or password: `states/error.html`, alert above the form, password field marked invalid and focused.
- Loading: the button shows "Signing in…" and is disabled.

## Notes and open questions
- One teacher per account; many teachers share one server, each seeing only their own data.
- No sign-up anywhere. The owner's first account is created on the server (`flask create-teacher --owner`); every other account comes from an invite. `flask reset-password` stays as the owner's fallback when email isn't working.
- Sign-in attempts are rate-limited per email and per address; after too many, the alert reads "Too many tries. Wait 15 minutes, or reset your password." with a link to S11.

## Change log
- First version, from the approved brief.
- Redesigned: modern look (Raleway headings, Inter body, new palette), light and dark themes, sample teacher Aamina and real subjects (Mathematics, Physics, Chemistry), sidebar with subject switcher instead of a "This subject" section. Requested in UX review.
- Hosted, invite-only app: "Forgot password?" link to S11 replaces the server-command note; invite-only line with a link to S09; brand panel copy no longer says it runs on your own servers. Requested in T-280.
