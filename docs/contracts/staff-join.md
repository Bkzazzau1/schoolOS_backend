# Staff who register themselves (join links)

Decided 2027-01-01. The school does not type a new staff member's details. It shares a link; the person fills in
everything about themselves and chooses their password; the owner approves them and chooses their role.

## The links

- **Shared link**: one at a time per school, to copy into a WhatsApp group or anywhere. It works for 30 days, and
  asking for it again after that makes a new one. "Make a new link" stops the old one working; it can be turned off.
  Anyone who opens it may register, and proves their email with a 6-digit code before the school sees them.
- **Emailed invitation**: sent to one address, used once, works for 14 days. A new invitation to the same address
  replaces the old one. The link proves the inbox, so there is no code, and the address cannot be changed.

The owner, principal and administrator can copy the shared link and send invitations. A link's secret is never
stored: it is an HMAC of the link's id with the server's secret key, so the app can show the shared link again.

## The pages (any browser, no app needed)

- `GET|POST /join/<link>/`: the form. Full name, email (fixed for an emailed invitation), phone, NIN, gender, date
  of birth, state of origin, home address, the job they were hired for, where they will work (the school's sections
  or "Office / whole school"), highest qualification (level, institution, course, year), next of kin, bank account,
  and password twice (Django's password rules). A phone or NIN already used at the school is refused without naming
  who holds it.
- `GET|POST /join/<link>/code/`: the code (30 minutes, 5 tries, a new one at most once a minute, at most 5 codes for
  one registration, registering again included). The registration waiting for a code is kept in the browser
  session, never in the address.

## Owner API

| Method | Path | Body | Who |
|---|---|---|---|
| GET | `owner/schools/<s>/staff-join/` | | owner, principal, administrator |
| POST | `owner/schools/<s>/staff-join/shared-link/` | `{fresh?: bool}` | owner, principal, administrator |
| DELETE | `owner/schools/<s>/staff-join/shared-link/` | | owner, principal, administrator |
| POST | `owner/schools/<s>/staff-join/invitations/` | `{email}` | owner, principal, administrator |
| POST | `owner/schools/<s>/staff-join/invitations/<id>/resend/` | | owner, principal, administrator |
| DELETE | `owner/schools/<s>/staff-join/invitations/<id>/` | | owner, principal, administrator |

The overview is `{sharedLink: {url, expiresAt} | null, invitations: [{id, email, status, sentAt, expiresAt, url}],
waitingForCode}`. An invitation's `status` is `sent`, `notSent`, `registered`, `expired` or `cancelled`; `url` is
given only while it can still be used. Refusals answer 422 `{code: "rejected", message}`.

## Deciding

A confirmed registration becomes an ordinary `staff_proposal` (`PROP-SELF-<id>`), pending, with `systemRole: ""`,
`selfRegistered: true`, `selfRegistrationId`, and `details` (gender, date of birth, state of origin, address, next
of kin, academics; never bank details). `proposedByMembershipId` is whoever made the link, so they cannot approve
the person they invited. The owner is notified (`staff_proposal`).

It is approved or declined like any proposal (`staff/schools/<s>/proposals/<id>/approve|reject/`). Approving needs a
`systemRole`; someone the owner authorised may choose only teacher, driver or support staff. Approving:

- fills the new staff file with what they entered (status `reviewed`: the owner has seen it);
- makes their login with the password they chose (`email_verified_at` set, no forced password change), or links the
  SkulGen account that already has that email (they proved the email is theirs; its password stays);
- emails them that they were approved, with their role and where to sign in. No phone-number password email.

Declining wipes their password and details (the proposal's `details` too), frees their phone and NIN, and emails
them that they were not approved, without the owner's reason.
