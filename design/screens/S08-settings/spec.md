---
id: S08
name: Settings
purpose: Your appearance, websites and data; for the server's owner also invites, the Ollama server and server backups
size: 1280x920
---

## Content and actions
- Sidebar: Settings is an account page. Reached from S02 (as in `screen.html`), the switcher reads **Choose a subject** and the subject pages are hidden. Reached from a subject page, the switcher keeps that subject and its pages stay, so the teacher can go straight back.
- Two roles. The **owner** (the account created on the server) sees everything below (`screen.html`). An **invited teacher** sees only their own settings (`states/teacher.html`); the owner-only cards are not rendered for them, not just hidden.

Owner only:
- **Invites** (top of the left column, "Only you see this"): email field and **Send invite** (sends an email with a one-time link to S10, valid 7 days). **Waiting to join** lists pending invites, newest first: email, "Sent <date> · works until <date>" (or an **Expired** chip and "expired <date>"), a resend icon (sends a fresh link valid 7 days from now and voids the old one; on an expired invite it is the way to renew it) and a cancel icon (removes the invite and voids its link at once; a status line "Invite to <email> cancelled." appears in the card, with no confirm dialog since nothing is lost). Accepted invites leave the list.
- **Ollama server**: address, embedding model, writing model, **Test connection** (server answers and both models are installed), **Save**. It serves every teacher on the server; changing the embedding model re-reads every teacher's sources.
- **Server backups**: the whole server, every teacher; daily at 03:00, last 14 kept; last backup time and size, **Back up now**, **Download latest**.

Everyone:
- **AI server** (invited teachers only, top of the left column): read-only status chip and one paragraph: the AI runs on a private Ollama server the owner looks after, nothing goes to a cloud AI service, other teachers can't see your data, and the whole server is backed up nightly.
- **Appearance**: Light / Dark / Match system (the sidebar toggle sets the same preference).
- **Your data**: **Download my data** (a .zip of this teacher's subjects, sources with their files, plans with every version, trivia and students; prepared in the background, the button reads "Preparing…" and the download starts when ready) and **Delete…** (one subject, or everything; type DELETE to confirm). Invited teachers can delete their account and everything in it; the owner can delete their data but not the owner account.
- **Allowed websites**: this teacher's own list, with which of their subjects use each; Add, and a trash icon to remove each site. **Allow any website** (open mode), off by default.
- **Assistant may search the web**: allows the "Sources + web" choice on S06.
- Sidebar status: the owner sees "Ollama server connected", linking here. Invited teachers see "AI server connected" (or "AI server unreachable" in red) as plain text, not a link.

## States
- Main: `screen.html`, the owner, connected, three pending invites (one expired).
- Invite sent: `states/invite-sent.html`, green status line under the field "Invite sent to <email>.", the new invite at the top with a **Sent** chip.
- Invite not sent: `states/invite-error.html`, field marked invalid and focused, red line under it. Messages: "<email> already has an account.", "<email> already has an invite waiting. Resend it below.", "That doesn't look like an email address.", "Couldn't send the email. Check the mail settings on the server and try again." (nothing is saved in that case).
- No pending invites: the list is replaced by one muted line, "No invites waiting."
- Invited teacher: `states/teacher.html`.
- Connection failed: `states/connection-failed.html`.
- Model missing: warning naming the model and the `ollama pull <model>` command to run on the server.
- Changing the embedding model asks for confirmation and re-reads all sources (progress on S03).

## Notes and open questions
- Model names shown are the current defaults from the architecture.
- No list of joined teachers or way to remove one in this version; the owner does that on the server. Worth adding if the number of teachers grows.
- Sending email needs a mail service configured on the server; which one is an architecture choice.

## Change log
- First version, from the approved brief.
- Redesigned: modern look (Raleway headings, Inter body, new palette), light and dark themes, sample teacher Aamina and real subjects (Mathematics, Physics, Chemistry), sidebar with subject switcher instead of a "This subject" section. Requested in UX review.
- Added Appearance, global allowed websites list with open mode, and the assistant web search setting.
- Simplicity pass requested in UX review: Remove is a trash icon; allowed-sites copy now says subjects choose from it in their settings (S02).
- Allowed websites: the subjects using each site sit under the site name instead of beside it, so long lists no longer wrap. Requested in UX review.
- Sidebar matches the subject context: reached from S02 it reads "Choose a subject" with the subject pages hidden; reached from a subject it keeps that subject. Collapsible sidebar. Requested in UX review.
- Hosted, invite-only app: owner-only Invites card (invite by email, pending invites with resend and cancel), Ollama server and Server backups; Your data card with Download my data; invited teachers get their own view with an AI server note. Size raised to 1280x920 to fit the owner's cards. Requested in T-280.
