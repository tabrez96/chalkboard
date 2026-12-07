---
id: S11
name: Forgot password
purpose: Ask for an email with a link to set a new password
size: 1280x800
---

## Content and actions
- Reached from **Forgot password?** on S01 (the email typed there is filled in), from S10's used state and from S12's expired state. Same split layout as S01.
- Heading "Forgot your password?", one line of help, **Email** (focused), **Send reset link**, "Back to sign in" (S01).

## States
- Main: `screen.html`.
- Sent: `states/sent.html`, mail tile, "Check your email". It always shows this, whether or not the email has an account, so the page never reveals who uses Chalkboard. "Nothing after a few minutes? Check spam, or send it again" (sends again; at most 3 emails per address per hour, then "Wait a few minutes and try again."). **Back to sign in** (S01).
- Not an email address: field marked invalid with "That doesn't look like an email address."
- Loading: the button reads "Sending…" and is disabled.

## Notes and open questions
- The reset email: subject "Set a new Chalkboard password"; body: the **Set a new password** button (link to S12), "This link works once, for 1 hour.", and "Didn't ask for this? Ignore this email; your password stays the same."
- Asking for a new link voids any earlier one.

## Change log
- First version: self-service password reset by email for the hosted app. Requested in T-280.
