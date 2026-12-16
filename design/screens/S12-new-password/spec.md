---
id: S12
name: Set a new password
purpose: Choose a new password from the link in a reset email
size: 1280x800
---

## Content and actions
- Reached only from the link in a reset email (`/reset/<token>`). Same split layout as S01.
- Heading "Set a new password", "For <email>."
- **New password** (focused, at least 10 characters), **Type it again**, **Save and sign in**: saves the password, uses up the link, signs the teacher out everywhere else, signs them in here and goes to S06 Today of the last subject, or S02.
- "Back to sign in" (S01).

## States
- Main: `screen.html`.
- Expired, already used or unknown link: `states/expired.html`, amber clock tile, "This link has expired", **Send a new link** (S11), "Back to sign in" (S01).
- Validation: under 10 characters ("Use at least 10 characters.") or the two don't match ("The two passwords don't match."): field marked invalid and focused, red line under it.
- Loading: the button reads "Saving…" and is disabled.

## Notes and open questions
- A short notice email ("Your Chalkboard password was changed") goes to the account after a reset, so a teacher notices a reset they didn't make.

## Change log
- First version: self-service password reset by email for the hosted app. Requested in T-280.
