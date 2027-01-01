# What the Flutter app must change to use this backend

One checklist, gathered from every feature doc, in the order the work should be done. **None of it is started**: there is
no app integration yet, by design. Each feature doc has the detail; this page is the plan.

Base URL: `/api/v1/`. Everything except the invitation link and sign-in needs a signed-in user. Send
`?membership=<id>` on any request when the person holds more than one role at a school (the server answers
`400 membership_required` with the list if you forget).

## A. Foundation (everything else depends on these)

| # | Change | Detail |
| --- | --- | --- |
| A1 (**done**) | A real `SyncTransport` that sends queued mutations to `POST sync/push/` | Answers: 200 accepted, 409 conflict, 422 rejected (with a message to show), 403 not a member. Same mutation id always gets the same answer, so retries are safe. `docs/architecture.md` |
| A2 (**done**) | Sign-in, token refresh, and secure token storage | `auth/token/`, `auth/token/refresh/`, `me/` |
| A3 (**done**) | Download with `GET sync/pull/?school=&since=` | Start at 0, apply records, keep `cursor`, repeat while `hasMore`. `"deleted": true` means remove locally. Send the record's `version` back as `baseVersion` when editing. `features/sync-pull.md` |
| A4 (**done**, except local-data purge) | Access: call `access/me/` after sign-in and on every sync; hide screens not in the list; handle `blocking` (fetch, push, `access/acknowledge/`, then delete local data); treat a 403 as "no longer allowed" | `contracts/access-control.md` section 8 |
| A5 (**done**) | Notifications inbox with an unread badge | Opens on `access_changed`. In-app only for now |
| A6 | Show the server's message whenever a change is refused (422) | Every feature relies on this |
| A7 | Stop trusting anything the server owns | Statuses, "who did it", "when", account links and totals now come from the server. Show what comes back after the next pull |
| A8 | Forgot password, on the sign-in screen | Proprietor/staff (email login): `POST credentials/password-reset/request/` `{email}`, then `POST credentials/password-reset/confirm/` `{email, code, newPassword}` — always show the same accepted message after the request step, never "no such account". Student/Parent (admission ID/phone login): `POST credentials/recovery/request/` `{identifier}` instead; no code is emailed, since the office resolves it. `docs/ACCOUNT_RECOVERY_CREDENTIAL_MANAGEMENT.md` |
| A9 | Sign out | Call `POST auth/logout/` `{refresh}` with the device's own refresh token before discarding stored tokens, so that token cannot be replayed if it leaked. This signs out this device only; it does not touch any other signed-in device. |

**Contract note for the sender.** The server remembers its answer to every mutation id, so sending the same id again gets
the same answer even if the payload changed. A change edited after it was first sent, or edited after it was refused, must
go under a **new** id. (The app does this; see `schoolOS-app/docs/BACKEND_INTEGRATION.md`.) Changes must also reach the
server in the order they were first made, because some records point at others (an appointment needs its section).

A known gap: if someone loses access to a record, their device keeps its old copy until the record next changes.

## B. Staff (`features/staff.md`) (**done** in the app)

1. **Approve and reject proposals by calling the endpoints** `POST staff/schools/{school}/proposals/{id}/approve/` and
   `.../reject/`, not by writing records. They need a connection; offline, the owner sees the proposal and decides later.
2. **Stop pushing updates to `staff_proposal`.** They are refused. Read the result after the next pull.
3. The proposal form already has the system-role dropdown; keep it.
4. Registration: the staff member fills their details and bank account; only they can enter the account number.

## C. Invitations and account linking (`contracts/invitations.md`, "As built") (**done**, except opening the link from the phone: no Android project yet)

1. **Open the link.** Register the HTTPS app link (Android App Links, and the Windows equivalent) for the school's web
   address, and accept a pasted link. Without the app the link opens the web page instead.
2. Call `GET invitations/{token}/` (preview), then the **accept page**: set a password, or sign in if the email already
   has an account (`sign_in_required`), then `POST invitations/{token}/accept/`.
3. Store the returned tokens, select the school, pull the person's records. The onboarding banner then appears.
4. Onboarding from the app: `GET/POST staff/me/onboarding/`.
5. **Owner screen** for invitation status, resend (with a corrected email), cancel and unlink:
   `owner/schools/{school}/staff/{staffId}/invitation/` and `.../unlink/`.

## D. Structure and appearance (`features/structure.md`) (**done** in the app)

1. **Send the default sections and appointments.** The app seeds them on the device only, so the server never gets them.
   Until they are sent as `create` mutations (sections first, then appointments), editing a section or making an
   appointment is refused.
2. Replacing a head sends two updates; send the appointment first.

## E. Payroll batches (`features/payroll.md`) (**done** in the app)

1. Send `update` (the stored record with a new `status`) for each step; `create` only for a new month. If a device has no
   copy of a month and sends `create`, the server says it exists: pull, then try again.
2. Do not work out approver, preparer or totals as trusted values. Show what the server returns.
3. Salary records now reach finance officers through pull, so they can build a batch on their own device.

## F. Scholarships and discounts (`features/concessions.md`) (**done** in the app)

1. Choose a request number that will not collide across devices; on a conflict, choose another. The app now uses the
   number of requests on the device plus 41.
2. Decide with an `update`: the stored record, a new `status`, and a `decisionNote` (required to decline).
3. Stop seeding demo requests on the device (they were never sent, so deciding them is refused).

## G. Dashboards (`features/dashboards.md`)

1. The owner overview reads `GET dashboards/schools/{school}/owner/`; finance reads `.../finance/`.
2. Show anything listed in `notAvailableYet` (students, attendance, results, fee collection, campus comparison) as
   unavailable, or keep using device data for it. Never invent figures.
3. `attention[].screen` is an access-catalog key, so the app can open the right page. Refresh on open and pull-to-refresh.

## G2. School life (`features/school-life.md`)

1. **Community**: stop keeping comments and a reaction count inside the post. Create a `community_comment` per comment
   and a `community_reaction` (id `<postId>:<membershipId>`) per like, and count on the device. Reporting creates a
   `community_report`. Show the author from the record.
2. **Noticeboard**: never raise `readCount` on the notice; it is the server's.
3. Show the server's message when a guarded change is refused (`pinned`, review ticks, public showcase).
4. Widen the screens for roles that may now add records (teachers, staff, parents), and hide controls for the rest.
5. Meal days use the lower-case day as id; boarding records use an id made from the dorm name.

## H. Owner screens that are new

- **Access & Activities** (`owner.access`) (**done**): role defaults, a per-person page (grant, block after sync or now, end date,
  note), reassign, waiting blocks, audit list; warn before granting a `sensitive` activity.
- **Invitation status** (C5) and a **needs your attention** list (G3).

## I. SkulGen Print (`features/print.md`) (report cards built in step 4; orders on the server in step 6; paying in step 7; printers and delivery in step 8)

1. Brand kit and design screens with live preview. **Report cards: done.** Exam sheets, memos, ID cards and school
   files come later.
2. Read the school's published design in place of the fixed layout, use the server's PDF when online, and keep printing
   on the device when offline. **`report_card_pdf.dart`: done.** ID cards: see item 6.
3. Order, approve, pay and follow a print order. These need a connection; only drafts are kept on the device.
   **Done in step 9**, on the server's endpoints (`contracts/print-orders.md`): an Orders tab on the owner's and
   administrator's SkulGen Print screen; a "SkulGen Print orders" entry in My Duties for a principal with
   `printing.order`, and on the Finance Office dashboard for whoever holds `printing.pay`.
   The owner's Jobs & Delegation screen needs the three new duties `printing.order`, `printing.approve` and
   `printing.pay` (done in the app with steps 6 and 7). Paying opens SkulGen's Paystack checkout in the browser; the
   Android app must not sell SkulGen's own subscription, but print orders are physical goods, so paying for them is
   fine there. A transfer's proof is uploaded through the media endpoints first.
   Following an order (step 8 on the server): show `delivery` (the day it is due out, then the carrier, tracking and
   note), a "It arrived" button (`confirm-delivery`, when `may.confirmDelivery`) and "Report a problem"
   (`report-problem` with a kind and what went wrong, when `may.reportProblem`), then SkulGen's answer in `problem`.
   The new states (with a printer, being printed, being checked, on its way, delivered, problem reported, on hold)
   come with `stateLabel`. Never ask for or show the printer: the school buys from SkulGen. Notification kind
   `print_order_dispatched` opens the order (`data.orderId`).
4. Add the `owner.printing` and `administrator.printing` screens in step with the server's access catalog. **Done.**
5. Exam sheets (step 10). Their design screens, downloads and a paper's objective answer sheet: **done** (app
   9b3e38b). Ordering them (`contracts/print-orders.md`, Exam sheets): **done** (app 4554531,
   `new_sheet_order_page.dart`). The report card order form must list only
   products of `kind` `report_card`; exam sheets need their own form: the sheet, blank (a quantity, with "Suggest"
   from `sheets/suggestion/`), extra (answer sheets only) or named (term, classes, one set each or one a subject,
   sets each), and the section's design for blank ones. Never show a choice with `setBy: "design"` (a booklet's
   pages). The order shows `sheet` (its booklet numbers once the files are made) and each file's `runs` and numbers;
   the pack labels file is one of the files.
6. Student ID cards (print.md 5, `contracts/design-format.md` "Student ID card settings"). **Done**: server and app,
   1 January 2027, with plastic card orders (`contracts/print-orders.md` "Plastic ID cards": "New order" offers them,
   the form lists only ID card products, the design sets the sides, and the order says the cards are valid once they
   arrive). As built in the app: the ID card design screen (product `id_card`: orientation, photo and its side,
   fields, the expiry date, the back, one signature); printing cards from the server when online
   (`POST designs/id-cards/check/` first, to say how many pupils' cards change, then `POST designs/id-cards/pdf/`
   with the pupils' registration ids, at most 100 a call, `layout` sheet or single), and "Replace a lost card" on a
   pupil's profile (`replace: true`); offline, the present device layout without a QR code (a lost card is only
   replaced online: a card drawn on the device would not cancel the lost one). A refusal (no published design with an
   expiry date, say) offers to print on the device instead. The web app reads the `X-Cards` headers (the server now
   lists them in `Access-Control-Expose-Headers`).
7. Packages (print.md 6, step 11). **Done**: server and app, 1 January 2027. `GET printing/packages/` gives the
   school's packages (`contracts/print-orders.md` "Packages"), and an order's `price` gains `includedQuantity`,
   `chargedQuantity` and `package`. The app shows the latest term's package on the Orders tab (what is included and
   left, and a note while its quantities are placeholders) and, in an order's price, how many its package covers free
   before the charged ones. A server without packages shows the orders alone. The app never sells a package or shows
   its price: SkulGen staff give it in the console.
8. A photo with a reported problem, and the deadline and delivery estimate (print.md 6). **Done**: server and app,
   1 January 2027. "Report a problem" may add a JPEG or PNG photo (up to 8 MB), made first through the media endpoints
   (`ownerType: "print_order_problem"`, `category: "print_problem_photo"`) and sent as `photoAssetId`; on 422
   `photo_not_ready` the app waits a moment and sends it again. `problem.hasPhoto` says one went. An order's `timing`
   gives the day it should arrive, the day to approve by for its term, and whether it may arrive after the term ends:
   the app shows the estimate and warns, and never stops the order.
9. Reprints (print.md 6). **Done**: server and app, 1 January 2027 (`contracts/print-orders.md` "Reprints"). An order
   that has arrived offers "Order a reprint" (`may.reprint`): the pupils to reprint, or a number of sheets, at the
   normal price, because a reprint the school makes is for its own mistake. The printer's mistake or damage on the way
   is a problem to report, and SkulGen makes that reprint free. A reprint shows what it reprints, why, and whether it
   is free (`price.free`: nothing to pay); an order lists its reprints.

## J. Question papers (`contracts/question-papers.md`, `features/print.md` 10.1) (**done**: server and app, 1 January 2027)

As built in the app: the teacher's and owner's Question Papers screens, the My Duties entry and the notification taps
are all there. The question editor shows each text's preview as it prints, with the maths drawn (`flutter_math_fork`;
a test draws every allowed command). Sending to CBT adds complete multiple-choice and true-or-false questions, with no
table or picture, to the teacher's one CBT draft, and only when that draft is empty or for the same class subject. A
true-or-false question goes as the options "True" and "False". CBT Practice now draws maths in questions and options,
for teachers and pupils. A paper's PDF that the server cannot make (503 `maths_unavailable` or `pdf_unavailable`)
shows the server's own words.

1. A Question Papers screen for teachers (`teacher.question-papers`):
   - their papers, and a new one for a class subject they teach
   - the editor: sections, the six question types, marks, tables, pictures, answer space and syllabus topics
   - a live preview that draws the maths
   - send for review, see what is missing (`problems`) and the reviewer's reason
   - download the paper and the marking scheme
2. Maths buttons that insert TeX from the allowed list (fraction, power, root, ×, ÷, ±, ≤, ≥, π, θ, degrees, angle,
   vector, chemistry...). A Dart TeX renderer draws the preview; the teacher never types code.
3. A Question Papers screen for the owner (`owner.question-papers`), and a "Question papers to review" entry in My
   Duties for the principal, section heads and whoever holds `papers.approve` (a new duty for Jobs & Delegation,
   "Approve question papers"). On it they approve, send back with a reason, reopen, and download.
4. The question bank: reuse a question, copying its pictures to the new paper. Send a multiple-choice question to a
   CBT test, and start a paper from a CBT test.
5. Notifications `question_paper_review`, `question_paper_approved` and `question_paper_returned` open the paper
   (`data.paperId`).

## K. Signing and printing lesson plans (`contracts/lesson-plan-signing.md`) (**done**: server and app, 1 January 2027)

1. A "My signature" screen for whoever signs lesson plans: draw the signature with a finger, or choose a photo of it
   signed on white paper; see the saved one. `GET/POST lesson-plans/signature/`.
2. A Lesson Plans signing screen: the plans waiting, signed and returned; open one to read it, sign it (with the
   saved signature, or draw one first) or return it with a comment; print it. Reached from the owner's menu
   (`owner.lesson-plans`, a new owner screen in the access catalog), from the principal's Approvals, and from My
   Duties for section heads and whoever holds the new duty `lessonplans.sign` ("Sign lesson plans" in Jobs &
   Delegation).
3. The teacher's Lesson Plans screen: plans grouped by week; "Download or print" for one week or every week of the
   term (`GET lesson-plans/pdf/`); who signed each plan, or who returned it and why.
4. Notifications `lesson_plan_to_sign`, `lesson_plan_signed` and `lesson_plan_returned` open the signing screen or
   the teacher's plans.

## Suggested order

A1 to A3 first (nothing works without sending and downloading), then A4 to A7, then C (people can only sign in through an
invitation), then B, D, E, F, G, H. Do D1 and F3 before testing those features, or they will look broken.

## Not on the server yet (so the app keeps using device data)

Students, attendance, academic results, fee payments and family accounts, campuses, and section or class audiences for school life. Records of these types are refused in production until their handlers exist.
