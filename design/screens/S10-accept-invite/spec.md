---
id: S10
name: Accept invite
purpose: Turn an invite email into an account: choose a name and a password
size: 1280x800
---

## Content and actions
- Reached only from the link in an invite email (`/invite/<token>`). Same split layout and brand panel as S01.
- Heading "Join Chalkboard", then "<Owner's name> invited you to plan your classes here. It's free."
- **Email**: read-only, filled from the invite, hint "From your invite. You sign in with it."
- **Your name**: required; shown in the sidebar and on S08.
- **Password**: required, at least 10 characters (hint under the field), focused on load.
- **Create account**: creates the account, uses up the invite, signs the teacher in and goes to S02 (empty, first run).
- Under the button: "Other teachers can't see your subjects or sources." and "Already have an account? Sign in" (S01).

## States
- Main: `screen.html`.
- Expired (more than 7 days old, or cancelled or replaced by a resend): `states/expired.html`, amber clock tile, "This invite has expired", ask the owner for a new one; **Sign in instead** (S01).
- Already used: `states/used.html`, "This invite was already used", the account is ready; **Sign in** (S01), "Forgot the password? Reset it" (S11).
- Unknown or mistyped link: same as expired (it doesn't say whether the link ever existed).
- Validation: empty name, or a password under 10 characters: the field is marked invalid and focused, with a red line under it ("Type your name." / "Use at least 10 characters."). Nothing is lost.
- Loading: the button reads "Creating your account…" and is disabled.

## Notes and open questions
- The invite email: subject "<Owner's name> invited you to Chalkboard"; body: one line on what Chalkboard does, the **Accept invite** button (the link), "This link works once, for 7 days.", and a line saying to ignore the email if it was unexpected.
- The email address can't be changed here: the invite is for that address.

## Change log
- First version: invite-only sign-up for the hosted app. Requested in T-280.
