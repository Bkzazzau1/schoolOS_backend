# Contract: signing and printing lesson plans

**Status: built on the server (`apps/lesson_delivery/`: `access.py`, `signatures.py`, `signing.py`, `plan_pdf.py`,
`views.py`) and in the app (`lib/features/plan_signing/`, the teacher's Lesson Plans screen), 1 January 2027.** The
app screens are described in `APP_CHANGES.md` section K.

A teacher writes a lesson plan for each timetabled lesson and submits it for signing. It goes to the head of its
stage. They sign it digitally with their own signature, or return it with what to change. The teacher then prints
their plans, one week at a time or every week of the term. Signed plans carry the signature; the rest are stamped
"Not signed yet".

Writing and submitting plans is unchanged: it stays in sync (entity `teacher_lesson_plan`). Signing, the signature and
the PDFs below need a connection. Add `?membership=<id>` to every call, as elsewhere.

## Who signs

| Person | Signs |
| --- | --- |
| Owner | Any plan, from their Lesson Plans screen (`owner.lesson-plans`) |
| Principal | Secondary plans |
| Section head (a `sectionHead` job assignment): the Head Teacher of Nursery or Primary | Plans of their own stage |
| Anyone with the duty `lessonplans.sign` | Plans within their stage if they have one, otherwise any |
| Anyone else, including other teachers and the administrator | Nothing (403, or "not found" for one plan) |

- Someone limited to one campus signs only that campus's classes.
- Nobody signs a plan they wrote or submitted.
- A signer opens a plan only once it has been submitted, never while it is a draft.

Before this, only the principal could approve, and only Secondary plans, so Nursery and Primary plans could never be
approved (and a lesson can only be recorded as delivered with an approved plan).

## States

Unchanged: `draft` → `submitted` → `approved` (signed) or `needsChanges` (returned). A returned plan is edited and
submitted again; its version rises and it waits for signing again. A signed plan is locked.

`sign` and `return` must send the `version` the signer read. An older one is refused with `changed`, so a signature is
always on what the signer saw. Each decision is kept for good, with the version it was made on.

## Your signature

Each signer keeps one signature: drawn with a finger in the app, or a photo of it signed on white paper.

- `GET  lesson-plans/signature/` → `{maySign, hasSignature, savedAt, picture, title}`. `picture` is the person's own
  signature as a `data:image/png` address, or null. `title` is what their signature will say they are.
- `POST lesson-plans/signature/` `{picture}`: a PNG or JPEG, base64 (a `data:` address is fine), at most 2 MB. Only
  someone who signs plans may (403 otherwise). The server cleans it: a photo's paper turns transparent, the picture is
  cropped to the signature and kept at most 1200 × 400 pixels. Returns the same as `GET`. Refusals: `not_a_picture`,
  `too_large`, `empty` (nothing drawn), `rejected`, `storage_unavailable`.

It is private: a media file (`ownerType` `staff_signature`, the person's membership id) that nobody can download,
not even through the media service. It leaves the server only printed on a plan the person signed, and on their own
signature screen. A new signature is used for plans signed from then on; every signed plan keeps the one it was signed
with.

The title is "Proprietor" for the owner, "Principal" for the principal, and otherwise the title of the job assignment
that lets them sign (the section head assignment first), for example "Head Teacher".

## Signing

- `GET  lesson-plans/signing/?view=waiting|signed|returned` → `{view, plans: [summary], hasSignature}`. Waiting plans
  come oldest first; signed and returned ones newest first. At most 200. Only signers (403 otherwise).
- `GET  lesson-plans/<plan>/` → a summary plus `term`, `session`, `room`, `objectives`, `starter`, `activities`,
  `assessment`, `resources`, `reviewComment`, `history` (each decision: `decision` signed or returned, `by`,
  `title`, `at`, `version`, `comment`), `may: {sign, return}`, and `hasSignature` (only while they may sign it).
  The plan's teacher may open it too.
- `POST lesson-plans/<plan>/sign/` `{version, requestId}`: approve it with the signer's signature. Refused with
  `no_signature` until they have one.
- `POST lesson-plans/<plan>/return/` `{version, requestId, comment}`: send it back. `comment` is required
  (`comment_needed`).

Both return the plan as `GET` does. `requestId` makes them safe to send again: the same request gives the same answer
and signs once. Other refusals: `not_allowed`, `locked` (not waiting for signing), `changed`, `rejected`.

`<plan>` is the plan's `canonicalPlanId`. A summary is `{id, planId, className, section, subject, lessonDate,
periodNumber, time, topic, teacher, state, version, submittedAt, reviewedAt, signed, signedBy, signedTitle, signedAt,
reviewerName, reviewerTitle}`.

The principal's Approvals screen may still approve through sync (entity `lesson_plan_review`, as before). The same
rules apply, a signature is needed, and now any signer may send one for the plans they sign.

## What the teacher sees

The synced `teacher_lesson_plan` payload gains `signed`, `signedBy`, `signedTitle`, `signedAt`, `reviewerName` and
`reviewerTitle`: who signed the current version, or who returned it. The `lesson_plan_review` payload gains
`signed`, `signerName` and `signerTitle`.

Notifications:
- `lesson_plan_to_sign` to each signer when a plan is submitted. A signer who has not read the last one is not told
  again, so a week of plans is one message. `data.planId` is the plan's `canonicalPlanId`.
- `lesson_plan_signed` and `lesson_plan_returned` to the teacher who wrote or submitted it. `data.planId` is the
  `canonicalPlanId`, `data.lessonPlanId` the synced id.

## Printing

- `GET lesson-plans/pdf/?week=YYYY-MM-DD`: the teacher's plans for the week (Monday to Sunday) holding that day.
- `GET lesson-plans/pdf/?termId=<id>`: every week of that term. With neither, every week of the current term.
- `GET lesson-plans/<plan>/pdf/`: one plan, for its teacher or whoever signs it.
- `GET lesson-plans/signing/pdf/?week=YYYY-MM-DD[&classId=<id>]`: for whoever signs plans, every plan they sign
  for that week, from every teacher, sent for signing or already decided (never a draft). Plans are ordered class by
  class (the class's level, then its name), then by day and time, and the first page also names each plan's teacher.
  With `classId`, one class only.
- `GET lesson-plans/signing/weeks/`: the weeks a signer can print, newest first, from 26 weeks back to 4 weeks ahead:
  `{"weeks": [{"week": "<Monday>", "plans": 12, "signed": 8, "classes": [{"id", "name", "section", "plans"}]}]}`.

The teacher's plans are the ones they wrote and the ones for lessons they teach now, in every state. Each plan is one
A4 page under the school's header: class, subject, date, period and time, term, room, topic (with its week) and
teacher, then objectives, starter, teaching activities, assessment and resources. A signed plan ends with
"Approved and signed", the signature, the signer's name and title and the date. Any other plan carries a red "Not
signed yet" stamp saying why: waiting for signature, returned (with the comment), or not sent yet. More than one plan
starts with a page listing them and how many are signed.

PDFs are made on request and never kept (`Cache-Control: private, no-store`). Refusals: 422 `nothing_to_print` (no
plans that week or term, no such term or class, or more than 400 plans), 403 for anyone who does not write lesson
plans (or, for the `signing/` ones, does not sign them), 503 `pdf_unavailable` when the server cannot make PDFs.
