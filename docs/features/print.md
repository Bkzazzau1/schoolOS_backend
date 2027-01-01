# Feature: SkulGen Print (specification)

**Status: phase 1 steps 2 to 9 built (`apps/designs`: brand kit, print logo, signatures and stamps, templates, design
format, publishing and versions; then the server's report card PDF with WeasyPrint, issued copies and the public QR
check; then the app's brand kit and design screens with live preview, its renderer reading the published design, and
the official PDF when online; then correcting a released card; then orders on the server, with placeholder prices
(`apps/printing`); then paying for them; then the console order board and the printer portal; then the app's order screens; then question papers on the server
and in the app (`apps/papers`, `lib/features/papers`); then step 10's exam sheets on the server (designs, blank and
named PDFs, booklet numbers, a paper's objective sheet, and ordering them from SkulGen Print); then student ID card
designs on the server and in the app (issued cards with their own QR code, the A4 sheet and the card-printer file),
and ordering plastic ID cards from SkulGen Print; then step 11's packages; see `docs/contracts/design-format.md`, `docs/contracts/print-orders.md` and
`docs/contracts/question-papers.md`).** The rest is planned. This is the brief
for building it, written against the code as it stood on
31 December 2026 (backend `975e684`, app `6f2f8cc`).

**The school releases its results; we deliver the printed report cards.** A school orders printed materials from inside
SkulGen, a partner printer produces them, and the school follows the order until it arrives. Schools also make their
documents look like their own: report cards, exam sheets, student ID cards, school files, memos and letterheads.

SkulGen is for nursery, primary and secondary schools. Printing for higher institutions is out of scope, and so are
controlling printing machines directly, a delivery driver app, and reprinting published textbooks without permission.

## 1. How to work on this

1. Read `docs/architecture.md`, `docs/MEDIA.md` and `docs/contracts/access-control.md` first. Their rules apply here.
2. **Check section 2 against the current code before building**, because the code may have moved on. Report
   differences and a plan, and wait for approval before the first migration.
3. Build one step of section 12 at a time, each in its own commit. Stop at the end of each phase for review.
4. Migrations only add. Never change or delete existing school data.
5. Do not invent prices, printers or business rules. Use settings with obvious placeholders and list the questions
   (section 13).

## 2. What already exists, and what is missing

| Area | Already there | Missing |
| --- | --- | --- |
| Report card data | `apps/report_cards`: `ReportCard`, subject lines, events; draft, submitted, reviewed, released | A frozen copy of what was printed; **a way to correct a released card** (4.3) |
| Report card PDF | App: `administrator/domain/report_card_pdf.dart`, one fixed design | School designs, signatures, grading key, QR code. It uses one `pw.Page`, so test that many subjects or long comments are not cut off |
| ID card PDF | App: `administrator/domain/student_id_card_pdf.dart`, 85.6 x 53.98 mm, ten to an A4 page, fixed colours | School designs, a back side, QR code, expiry, replacements |
| School look | `apps/structure/appearance.py`: theme, two colours, a logo | Motto, contacts, signatures, stamp, and **a logo good enough to print** (3.1) |
| Files | `apps/media`: private storage, checks, malware scan, short-lived links, jobs | An owner kind and categories for print files |
| Student photos | `apps/students/passport.py` | A check that the picture is good enough to print |
| Server PDFs | `apps/smartcollect/pdf.py`, a small table writer | Images, embedded fonts and designs. Do not stretch that file to do this |
| Payment | `apps/billing`: Paystack provider, `PaymentAttempt`, webhook | `PaymentAttempt` belongs to a subscription invoice, so print orders need their own payment record |
| Paid features | `premium_access.py`: `report_card_generation`, `student_id_cards` | Codes for print packages, if the team wants them |
| Permissions | `apps/access`, 115+ activities, `require_activity()` | Printing activities |
| Operations side | `apps/console`, gated by `is_staff` | Print orders, prices, printers |
| Memos and letterheads | Nothing | All of it |
| Exam sheets | Nothing | All of it (section 5) |

`apps/schoolstore` sells items to **families**. Print orders are bought by the **school** from SkulGen. Keep them apart.

## 3. School designs

Built once, used by every product. New app: `apps/designs/`.

### 3.1 Brand kit

- Extends the existing appearance record; it does not replace it. Theme, colours and small logo stay where they are.
- Adds motto, address, phone, email, website, signatures and stamp.
- **Print logo.** The app shrinks the current logo to at most 256 px and 140 KB. At 300 dpi that is only about 2.2 cm
  wide, so it will look blurred on a file cover. Keep it for screens, and store a separate high-quality print logo in
  `apps/media` (the `school_logo` category). Never put the large file in a sync record.
- Signatures and stamps are private media files. Only the owner, or someone the owner names, may add, replace or use
  them. Record every use.

### 3.2 Designs

Guided templates, **not a free drawing canvas**: the school picks a template, changes the allowed settings and sees a live
preview. This is easier on a phone and cannot produce a design that will not print.

| Product | The school can change |
| --- | --- |
| Report card | Template, colours, header, watermark, which optional fields show, labels, subject order, grading key, position on or off, attendance on or off, photo on or off, signatures, footer |
| Exam sheet | Type, pages, header, print logo, exam title, which candidate fields show, instructions, marks table, ruled, plain or graph, number of questions and options on an objective sheet, footer |
| Student ID card | Portrait or landscape, front and back, colours, photo position, which fields show, expiry date, return address |
| School file (folder) | Cover colour, print logo, motto, cover text, contacts, name and class lines |
| Memo and letterhead | Header, footer, colours, reference number format, signatory |
| Other products | Logo, colours and cover text, in the areas the product allows |

- **Locked everywhere:** scores, averages, grades, position, CA and exam parts, student identity, comments, QR code, safe margins and
  minimum text size. A school may hide an optional field but can never type over a result.
- A design is `draft`, then `published`. Publishing makes a new version. Old versions are kept, and an order keeps the
  version it was approved with.
- One school default, with optional designs per section (nursery, primary, secondary).
- "Reset to template" and "copy design".
- Before publishing, refuse a logo too small for its printed size, unreadable colour contrast, text that does not fit
  and missing required fields.
- Preview with sample data that includes a long name and many subjects.

Designs may be edited offline as sync records (`school_design`) with their own handler. Publishing needs a connection
and is a server endpoint.

### 3.3 One look, two renderers

The app prints offline today and must keep doing so. Orders need a file the server made and froze. To stop the two
drifting apart:

- One versioned JSON format describes a design. Both sides read it, and refuse a setting they do not know rather than skip it.
- The **server** file is the official one for every order.
- When online, the app downloads the server PDF. When offline, it draws the same design with the existing Dart code.
- Keep shared example designs as test fixtures in both repositories.

Choose the server PDF library in the plan. It must embed fonts that support Nigerian names and characters (including
Hausa ɓ, ɗ and ƙ, and Yoruba and Igbo marks), place images, draw QR codes and run in the current `Dockerfile`. Compare
ReportLab and WeasyPrint, and check licences and image size.

**Chosen (31 December 2026): WeasyPrint**, with Noto Sans (SIL Open Font License) for every letter of Nigerian names.
The live server runs under systemd, not the `Dockerfile`, and already has the Pango, HarfBuzz and cairo it needs. The
app's own PDFs moved from the built-in Helvetica to Noto Sans at the same time: Helvetica had dropped Ƙ, Ɓ, Ɗ, ẹ, ọ
and ṣ from printed names.

## 4. Report cards

### 4.1 What may be printed

- Only a **released** card can be ordered. A card in any other state may be previewed with the existing "NOT YET
  RELEASED" notice.
- Read results only from `apps/report_cards`. Never recompute or accept a score from the app.
- Show only what exists: CA, exam, total and grade for each subject, average, position, attendance percent and the two
  comments. CA and exam are the parts of the total set by the assessments' weights (`apps/report_cards/breakdown.py`).
  Cards compiled before the parts were kept have only a total, and a design must still print them properly.

### 4.2 Check before ordering

For the chosen term and classes, list students with no released card, missing scores, missing comments or a missing photo
(when the design shows one). Someone must fix each one or leave the student out on purpose; the choice is recorded.

### 4.3 Frozen copy and corrections

- On approval, save an `IssuedDocument`: the exact data, the `ReportCard.version`, the design version, the PDF and its
  checksum. Nothing later changes it.
- **Correcting a released card (built in step 5; agreed 31 December 2026).** The Proprietor or the Administrator
  reopens the card, saying why. This is the sync action `reopen` on `academic_report_card`, with `reason` (at most
  1000 characters), refused for a card that is not released or is in a closed term.
  - The card becomes a draft again, its version goes up, and a `reopened` event keeps the reason. The family sees
    that event in the card's history once the card is released again.
  - The card then goes through compiling, submitting, Principal review where the section has it, and release, like
    any other card.
  - Until it is released again, the pupil and their parents no longer have it: sync sends it to their devices as
    deleted (`EntityHandler.withdrawn`).
  - Every printed copy becomes `replaced` at once, in the same transaction, so its QR check stops saying genuine
    before any corrected copy exists.
- A corrected card is a new issue. The old one becomes `replaced`.
- **As built in step 3:** a released card's PDF is issued the first time anyone who may see the card asks for it, and
  that `IssuedDocument` is the frozen copy: the same card version, design and look always give back the same file. An
  order (step 6) will approve copies already issued rather than make new ones. Today an older copy becomes `replaced`
  when a newer card version is issued, and (step 5) as soon as the card is reopened for correction.

### 4.4 QR check

- `GET /verify/<token>/` is public. The token is random (at least 128 bits) and never a student, card or admission
  number.
- It shows only: valid, replaced or cancelled; school; session and term; the student's **initials**. Never scores, full
  name, photo or contacts. These are children's records.
- Rate limit it, mark it `noindex`, and give the same answer for every unknown token.

## 5. Exam sheets, ID cards, school files, memos

**Exam sheets.** The paper students write their answers on, carrying the school's own design. These are not question papers,
which are secret and have their own rules in section 10.

| Type | Use |
| --- | --- |
| Answer booklet | Cover page and ruled pages, stapled: 4, 8, 12 or 16 pages |
| Single answer sheet | One leaf, both sides, for tests and lower classes |
| Extra sheet | For a student who fills the booklet |
| Objective sheet | Numbered questions with options A to D or A to E to shade |
| Graph or drawing sheet | Mathematics, sciences and drawing |

- The cover may show the school name, logo and motto, exam title, session and term, name, admission number, class, subject,
  date, instructions, a marks table for the examiner, and invigilator and examiner signatures.
- **Blank or named.** Blank sheets are ordered by quantity. Named sheets have each student's name, admission number and
  class printed from the roster, sorted by class. Leave subject and date blank unless the school orders per subject.
- Suggest a quantity from the number of students, subjects and sheets each, plus a spare percentage (a setting). The school
  can change it.
- Booklets have a serial number from the server, unique within the school. Print the number range on each pack, so the
  school can record what was used, spoiled and returned. A serial number never contains a student's admission number.
- Booklet page counts are multiples of four. The print file has the pages in reading order, and the job sheet states the
  size, paper, binding and page count.
- Marking objective sheets by phone camera is a later idea. Keep the corner marks and spacing fixed now, so that sheets
  already printed can still be read if it is built.
- Once a design is published, a school may also download a sheet and print it itself.

*As built on the server (step 10, 1 January 2027):* the four sheet products are designs like the report card
(`apps/designs/sheet_format.py`, `sheet_html.py`, `sheets.py`; settings in design-format.md). Only the server draws
them. Every page is a box of fixed size, so a sheet has exactly its pages whatever is written on it; ruled lines and
graph squares are backgrounds behind the cover. An objective sheet's answer boxes are drawn once and stamped on every
pupil's copy (`stamp.py`, with pypdf), so a class of 45 takes about two seconds. Booklet numbers come from
`serials.py` (`SerialCounter`, `SerialBatch`). Named sets read the class roster through `designs/sources.py` (the
report cards feature registers it: active enrolment only). Ordering them from SkulGen Print (`apps/printing/
sheet_orders.py`, `sheet_files.py`; print-orders.md, Exam sheets) takes blank quantities, extra sheets, or named class
sets (one set a subject if asked), with the suggested quantity (10% spare, a placeholder setting). The print worker
numbers the booklets in the files' order, draws them 400 pages at a time into files of at most 2000 pages (one of 16-
page booklets is about 6 MB and a minute's work), and adds a file of pack labels (50 booklets a pack, a placeholder).
The printer's job sheet states size, paper, binding and pages. Prices are placeholders (migration printing.0006).

**ID cards.** Keep the present size and the present rule that no health, family, fees or date of birth appears. Do not
print a home address; use the school's phone for lost cards. The QR code has its own token and shows only valid, expired or
cancelled, and the school. Issuing a replacement cancels the old card. Keep `student_id_cards` as the paid-plan check.
Keep the A4 sheet for schools that print their own, and add a one-card-per-page file with bleed for plastic card printers.

*As built (1 January 2027), with the owner's choices of that day:* the QR check also shows the pupil's full name
(never the photograph, class or numbers), and each design has an expiry date the school picks (`expiresOn`, needed to
publish). A pupil keeps the same card, and QR code, while nothing on it changes; a change gives a new card and the
older one shows "replaced"; replacing a lost card makes the older one "cancelled"; a card past its date shows
"expired". Each section may have its own design; across or upright; a back with the school's own address and
contacts. Plastic cards can be ordered from SkulGen Print (placeholder prices, migration printing.0007): they are
"not valid yet" until the order is delivered, then each pupil's other cards show "replaced". The printer's job sheet
says CR80 PVC, 3 mm bleed, one side a page, and whether each card has a back. See design-format.md "Student ID card
settings" and print-orders.md "Plastic ID cards".

**School files.** A cover made from the brand kit, always with a proof the school approves before production.

**Memos and letterheads.** Type a memo on the school's letterhead, give it a reference number from the server, then
download, print or order it. Draft, then issued; an issued memo is not edited, it is replaced. Sending to parents or staff
stays with `apps/announcements`.

## 6. Orders

New app: `apps/printing/`.

1. The school chooses a product, classes or quantity, and options.
2. The server counts and prices it. The app never sends a price.
3. The school previews the real file and approves it.
4. The school pays the deposit.
5. SkulGen assigns a printer, who produces it.
6. The school confirms delivery or reports a problem.

```
draft -> awaiting_approval -> awaiting_payment -> confirmed -> assigned -> in_production
      -> quality_check -> dispatched -> delivered -> closed
side: cancelled, on_hold, disputed
```

- Allowed moves live in one module and everything else is refused. Every move is an append-only event with who, when and
  why.
- The school may cancel before `in_production`; after that, only SkulGen may.
- A reprint is a new order linked to the old one, with a reason: printer error, school error or delivery damage.
  **As built (1 January 2027, `apps/printing/reprints.py`):** whose fault it was decides who pays. The printer's
  mistake or damage on the way is free to the school, delivery too; SkulGen makes it in the console, from the
  problem the school reported, and recovers the cost from the printer outside SkulGen. The school's own mistake is
  at the normal price, as a new order, and counts against its package; the school makes it in the app. Either way
  it starts as a draft of the same product, term, classes and choices, with only the pupils chosen (blank and extra
  sheets: a number, a free one at most as many as the order had), and is checked, sent and approved as usual. A free
  one is confirmed as soon as it is approved. Only an order that has arrived (delivered, closed, or with a problem
  open) is reprinted.
- Each request carries a `request_id`, so a double tap makes one order (as in `StoreOrder`).
- Drafts may be kept on the device. Everything from approval onward needs a connection and uses endpoints, not sync push.

**As built in step 6** (`apps/printing`, contract `docs/contracts/print-orders.md`):

- Orders are endpoints, drafts included. The app never sends a price, quantity, state or approver.
- An order is made from a term and classes. The check before ordering (4.2) runs on every change, and a pupil is left
  out only with a reason.
- Sending an order for approval makes its files in the background (`run_print_jobs`). Each file is one class, and its
  pages are the issued copies themselves, joined page for page. If a card stops being printable meanwhile, the order
  goes back to draft with the reason.
- Approving needs the total the person saw, and copies the price onto the order. A card reopened after the files were
  made stops approval. One reopened after approval leaves the frozen file as it is, and is shown as replaced.
- The principal orders only with the duty `printing.order`. The administrator approves only with `printing.approve`.
  Both are given in Jobs & Delegation.
- Ordering stays off until SkulGen turns it on for the school (`print_orders <school> on`).
- Prices are placeholders (migration `printing.0002`), and every band is marked so.
- Packages, deadlines, delivery estimates and reprints came with their own steps: all are built now.

**Packages.** Set per student, per term, in the console. A package lists what it includes and how many.

| Package | Includes |
| --- | --- |
| Basic | SkulGen software |
| Standard | Software, printed report cards and customized exam sheets |
| Full | Standard, plus exam papers and branded books and files |

An order uses the school's included quantity first and charges only for the extra. Unused quantity does not carry over to the
next term unless the team decides that it should.

**As built in step 11** (1 January 2027; `apps/printing/packages.py`, `docs/contracts/print-orders.md` Packages).
Decided: an included quantity is per pupil, per term; SkulGen staff give a school its package in the console once the
school has paid SkulGen for it outside the app, and the app only shows what is included, used and left (the Android
app never sells it); what is left at the end of the term is lost, and delivery is always charged.
- The catalogue (Basic, Standard, Full) is in the Django admin. Its quantities are placeholders (migration
  `printing.0008`): a report card, 10 answer booklets, 10 objective answer sheets and 2 graph sheets a pupil a term
  in Standard and Full. An order a placeholder package covers has a placeholder price, so nobody pays it.
- The console's Print, Packages page gives a school a package for one of its own terms, with the pupils it paid for
  (its billable pupils are suggested), changes it, or takes away one no order has used.
- The price: the band is for the whole quantity, the package covers what is left of it first, and only the rest is
  charged (setup only when something is). Rush is a share of the whole order. Approving keeps how many were covered
  (`included_quantity`) and locks the package; taking the approval back or cancelling gives the share back.
- The app shows the package for the latest term on the Orders tab, and each order's price says how many its package
  covers.

**Prices.** Kept per product, options and quantity band, with a start date. Support minimum quantity, setup, delivery,
discount and rush fee. Copy the price onto the order when it is approved. Store amounts as `*_minor` (kobo) integers, like
`apps/billing`. The printer's cost is stored separately and is never sent to a school.

**Deadlines.** SkulGen sets an order deadline per term and a daily capacity per printer. Show an estimated delivery date
before approval and flag work at risk of being late.

**As built** (1 January 2027; `apps/printing/timing.py`). Decided: the deadline is one number SkulGen sets, the days
before a school's term ends, and an order approved later is warned and flagged, never refused. The order's `timing`
gives the estimated arrival (printing in front of it at the printers' combined daily capacity, then the days on the
road), the term's end and the deadline; the console's Print board sets both numbers and flags an order approved
after its deadline until it is delivered. A photo can be sent with a reported problem (only SkulGen staff open it).

## 7. Payment

- A deposit (a setting, in percent) is due before `confirmed`, and the balance before `dispatched`. SkulGen staff may
  override with a recorded reason.
- Reuse the Paystack client and the webhook's signature check, with a separate `PrintPayment` record. **A print payment
  must never mark a subscription invoice paid, or the other way round.** Route webhooks by our own reference.
- Check amount, currency and reference on the server. The same webhook twice counts once.
- Bank transfer: the school uploads proof, and SkulGen staff confirm it.
- Do not mix this with `apps/bankconnect`, `apps/smartcollect` or `apps/mandates`. Those collect school fees for schools.

**As built in step 7** (`apps/printing/payments.py`, contract `docs/contracts/print-orders.md`, "Paying"):

- `PrintPayment`, one per try, with our own references: `skp-` for Paystack and `skt-` for transfers. The Paystack
  webhook routes by prefix (`apps/billing/payment_routes.py`), so a print payment only ever reaches print orders and a
  subscription bill's `sos-` reference never does. Dedupe stays the webhook's own (`ProviderWebhookEvent`).
- The server sets the amount from the approved price: the deposit, or everything still owed. The status, amount,
  currency and reference are checked; a payment that does not match is marked failed and recorded, never counted.
- The deposit and balance rules live in `states.move`, so no one can confirm or dispatch an unpaid order, whoever
  moves it. The server confirms an order the moment its deposit is in.
- Nobody pays a placeholder price. An order approved at placeholder prices has its approval taken back
  (`withdraw-approval`, allowed only while nothing is paid) and is approved again at the real price.
- Bank transfer: offered only once `PRINT_TRANSFER_*` are set. The proof is a private media file
  (`print_order_payment`, `print_payment_proof`). SkulGen staff accept or refuse it, and may let the deposit or the
  balance go with a reason, using `manage.py print_payments` until the console order board (step 8).
- The school may not cancel once anything is paid or a transfer is waiting to be checked. Money arriving after a
  cancel, or above the total, is recorded for SkulGen to return. Refunds themselves are handled outside SkulGen for now.
- Who pays: the owner; an administrator or the finance officer (`accountant`) with the duty `printing.pay`. Someone who
  only pays sees approved orders on their campus, never the pupils or the files.
- Live, it stays off until SkulGen's Paystack key is set (`PAYSTACK_SECRET_KEY`) and real prices replace the
  placeholders.

**As built in step 8** (`apps/printing/production.py`, `delivery.py`, `partners.py`; console `apps/console/print_views.py`;
portal `apps/console/printer_views.py`):

- The console's **Print** tab: a board of every order past approval, with flags for what needs SkulGen's eye (a
  problem reported, a transfer to check, a confirmed order with no printer after two days, a job late or due within a
  day, a printer who has not answered in a day, an order checked but held back by its unpaid balance). One order's
  page shows the price with the printer's cost and SkulGen's margin, the payments (accept or refuse a transfer, let the
  deposit or balance go), the printer's job, the files (each staff opening is recorded too), the downloads and the
  history. The board also turns a school's SkulGen Print on or off. `manage.py print_payments` still works.
- Staff give a confirmed order to an active printer with the day it must go out by and a packing note. The printer is
  emailed (order reference, product, quantity and due day only). Staff may take a job back before printing starts, and
  may do any printer step for a printer who phoned in, recorded as SkulGen's.
- **Printers** page: add a printer (name, contact, area, daily capacity), switch one off, give someone a login (a new
  login gets a temporary password shown once and must change it), and take a login away. A SkulGen staff login, a login
  that signs in to a school, or a switched-off login is refused; a printer's login that later joins a school loses the
  portal.
- The order goes out only once its balance is paid or let go (`states.move`, step 7). The printer is told only "not
  cleared yet", never why.
- The school: `confirm-delivery` (dispatched to delivered) and `report-problem` (missing, damaged, wrong, late or other,
  with what went wrong). Staff answer a problem with what they did (resolved, reprint, refund or no action), which the
  school sees, and the order closes. Staff may also mark an order delivered for a school that phoned, close a delivered
  order, put an order on hold with a reason and release it to where it was, and cancel it with a reason at any time
  before it closes: the printer's job ends, open checkouts close, and money already paid is recorded
  (`money_to_return`) for SkulGen to return outside SkulGen.
- The school's order shows when it is due out, the carrier, tracking and note, and when it arrived; never which printer
  made it, nor the reasons a printer gave SkulGen (accepted, declined, taken back, quality note). Their steps show as
  "SkulGen".

## 8. Who may do what

| Person | May |
| --- | --- |
| Proprietor | Everything for the school: brand kit, publish, approve, pay, confirm delivery |
| Administrator | Edit designs, prepare orders, follow delivery. Approve or pay only if the owner grants it |
| Finance officer | See and pay approved orders, if the owner grants it (`printing.pay`, built in step 7) |
| Principal | Preview. Order only if the owner grants it |
| Teacher | Set a question paper for a subject they teach (section 10). No prices or orders |
| SkulGen staff (`is_staff`) | Products, prices, printers, assignment, payments and disputes, in the console |
| Partner printer | Only the jobs assigned to them |
| Public | The QR check only |

- Add `owner.printing` and `administrator.printing` to the access catalog, and matching screens in the app. Tests pin the
  catalog to the app's navigation keys, so change both repositories together. Call `require_activity()` on every endpoint.
  **Built in step 4** (`apps/designs/access.py`, checked by every designs endpoint and by the draft handler).
- **A partner printer is not a school member and must never be `is_staff`,** because that opens the whole console. Give them
  their own `PrintPartnerUser` link and a separate portal at `/printer/`.
- Test isolation for every endpoint: another school, a sibling campus and another printer must all be refused.

## 9. Printer portal

A small, phone-friendly web page: assigned jobs, quantity, options, due date and packing notes. It never shows the school's
price, margins or student lists. Files open through short-lived links, every download is recorded, and access ends when the
job closes. Actions: accept, decline with a reason, start, quality checked (with a photo), dispatched.

**As built in step 8:** `/printer/` on the console host (`PRINTER_PORTAL_URL`). Its own sign-in, which locks an email
for 15 minutes after 5 wrong passwords (`SignInLock`), and a password page a new login must pass first. SkulGen staff
and school logins are refused. The printer sees the jobs offered to them, in hand and sent out in the last 60 days:
reference, product, quantity, choices, rush, the school's name and area, due day and packing note. Files open only
after the printer accepts, and only while the job is accepted, printing or checked and the order is not on hold or
cancelled: each link is signed for that login and job, lasts 10 minutes, and every opening is recorded
(`PrintFileDownload`). The quality-check photo is a JPEG or PNG under 8 MB, checked by its first bytes, kept as a
private media file (`print_quality_photo`). Another printer's job is "not found".

## 10. Exam papers

### 10.1 Setting questions in SkulGen (agreed with the owner on 1 January 2027)

The owner asked for "a flexible way of setting questions and print, like mathematics". Teachers set the paper in SkulGen
rather than uploading a finished file, so the school's papers look alike and the questions can be reused.

- **A paper:** subject (a class subject the teacher teaches), class, term, kind (test, exam or assignment), title, time
  allowed, general instructions, and sections. A section has a title ("Section A: Objective"), its own instructions,
  and "answer all" or "answer any N". Marks are added up by the server.
- **Question types:** multiple choice (A to D or A to E, one right answer), true or false, fill in the blank, short
  answer, matching (column A to column B), and theory with parts (a), (b) and (i), (ii), each part with its own marks.
- **Writing a question:** plain text with bold, italic and underline; maths; a table; and a picture (a diagram, map or
  photo) as a private media file. Theory questions say how much answer space to leave: none, a number of lines, or a
  graph box.
- **Maths:** a row of buttons inserts a fraction, power, subscript, square or other root, ×, ÷, ±, ≤, ≥, ≠, π, θ, degrees,
  angle, triangle, vector, sum and the like, with a live preview, so a teacher never types code. It is stored as TeX
  between `\(` and `\)` (so a dollar sign in a money question stays a dollar sign). The app draws it with a Dart TeX renderer; the server draws it as vector shapes inside the PDF,
  so fractions and roots print as in a textbook. Chemistry (H₂O, arrows) uses the same.
- **What comes out:**
  - the question paper, with the school's header from the brand kit, candidate lines, the instructions box, "Page 1
    of 4", "Turn over" and "End of paper", and a larger type size for lower classes;
  - the marking scheme (answers, marks and the teacher's guide), never printed on a pupil's copy;
  - a matching objective answer sheet (section 5).
  Shuffled versions (A, B, C) of the objective section are a later idea.
- **Question bank:** every question is kept by subject, class level and syllabus topic, for reuse in later terms. A
  multiple-choice question can go into a CBT test (`apps/cbt`) in one tap, and a CBT test's questions can start a paper.
- **Approval:** the teacher drafts it and sends it for review. The principal (secondary) or head teacher (primary), by
  their stage scope, or someone the owner gives an exam duty, approves it or returns it with a reason. An approved paper
  is locked; any change sends it back for review.
- **Printing:** first, the school downloads the approved paper and prints it itself. Ordering papers through SkulGen
  Print comes after the protections in 10.2.

### 10.2 Keeping papers secret

One leaked paper would damage trust in the whole platform.

- Seal the questions and every paper file with a key kept outside the database (the vault that already seals credentials
  and bank details). Do not rely on private storage alone.
- Only the teacher who set it, whoever approves it and the owner may open it. SkulGen staff see the order, not the paper.
- Send it only to printers approved for exams, only inside a set time window, after a second sign-in step.
- Mark each printer copy with its job code so a leak can be traced.
- Record every view, download and refusal in a log nobody can edit.
- Track sealed packs: number, subject, class, quantity, who sealed it, who received it, seal intact or not.
- Remove access after production and delete papers after a set period.
- Never put a subject or any content in a notification.

This lowers the risk but cannot stop someone photographing a page. Printer agreements and supervised production are still
needed.

## 11. Data, files and jobs

| App | Models |
| --- | --- |
| `designs` | `BrandKit`, `DesignTemplate`, `SchoolDesign`, `SchoolDesignVersion`, `IssuedDocument`, `SchoolMemo` |

As built in step 2: the brand kit and the drafts are synced records (`school_brand_kit`, `school_design`), not models,
so they are edited offline like everything else; templates are code (`apps/designs/templates.py`), because each one is
a layout both renderers must draw; `SchoolDesignVersion` is a model. `IssuedDocument` was built in step 3 (one per issued copy, with its check
token); `SchoolMemo` comes with memos (phase 3). One card's PDF is made while the person waits (well under a
second to two seconds); whole-class files for orders go through the job queue below.
| `printing` | `PrintProduct`, `PrintPriceBand`, `PrintOrder`, `PrintOrderItem`, `PrintOrderEvent`, `PrintPayment`, `PrintPartner`, `PrintPartnerUser`, `PrintJob`, `PrintDelivery`, `PrintDispute`; phase 2: `ExamPaper`, `ExamPack` |

As built in step 6: `PrintProduct`, `PrintPriceBand`, `PrintOrder`, `PrintOrderItem` and `PrintOrderEvent`. Three more
models came with them:

- `PrintSchoolSetting`: the `print_enabled` switch and the next order number.
- `PrintFile`: one class's file, a private media file of category `print_file`.
- `PrintFileJob`: the background work that makes the files.

`PrintJob` stays the name for a printer's job (step 8). `PrintPayment` was built in step 7.

As built in step 8: `PrintPartner`, `PrintPartnerUser`, `PrintJob`, `PrintFileDownload` (append-only) and
`PrintDispute` (`apps/printing/partner_models.py`). `PrintDelivery` was folded into `PrintJob` (due day, carrier,
tracking, note, sent time) and the order's events (delivered). `PrintOrderEvent` gained `printer_user`. One open job and
one open problem per order, enforced by the database.

Built since, on 1 January 2027: reprints as linked orders (`PrintOrder.reprint_pupils`, migration `printing.0011`),
an estimated delivery day before approval and a per-term order deadline (`PrintServiceSetting`, `printing.0010`), and a
photo with a reported problem (`PrintDispute.photo`, `printing.0009`).

- UUID keys. Every school-owned row carries `school`, and rows with money or authority use `PROTECT`.
- Features do not import each other. `designs` needs results and student data, so have `report_cards` and `students`
  register a data provider with it, in the way `apps/media/registry.py` works.
- Print files are media assets of type `generated_document`, private. A single file may be at most 25 MB today, so make one
  file per class and measure the real sizes with photos.
- Making files is slow. Run it from a durable job queue (`manage.py run_print_jobs --loop`), shaped like `run_media_jobs`,
  with its own `Procfile` line. No Celery.
- Use `apps/notifications` for messages. Never put student data in one.
- A per-school switch, `print_enabled`, off by default.
- No Python file over 700 lines.

## 12. Build order

**Phase 1: report cards and exam sheets**

1. Check this document against the code; agree the plan, PDF library and correction flow.
2. `designs`: brand kit, print logo, templates, versions and permissions.
3. Server report card PDF, with fonts, long content and QR check.
4. App: brand kit and report card design screens with live preview.
5. Correction of released cards.
6. `printing`: products, prices, checks, orders and frozen files.
7. Payments.
8. Console order board and printer portal.
9. App: order, approve, pay and follow.
10. Exam sheets: answer booklets and single sheets first, then extra, objective and graph sheets.
11. Packages and their included quantities.
12. Pilot with 3 to 5 schools.

**As built in step 9** (app `lib/features/print/`): the owner's and administrator's SkulGen Print screen has an Orders
tab: the school's orders, a new order (product, term, classes, choices, rush, note), and one order's page with its
price, pupils to fix or leave out, files to open, payment (SkulGen's Paystack checkout in the browser, or a bank
transfer with its proof), delivery, a problem to report, and history. Every button is one the server's `may` allows,
and the server checks again. A principal with `printing.order` reaches the orders from My Duties; whoever holds
`printing.pay` (the finance officer) from the Finance Office dashboard, and sees no pupils, files or history.

**As built: question papers on the server** (`apps/papers`, 1 January 2027; `docs/contracts/question-papers.md`).
- Setting a paper: sections, the six question types, marks in halves added up by the server, tables and pictures.
- Maths: written as TeX from an allowed list and drawn in the PDF as vector shapes (ziamath).
- Review: by the owner, the principal (Secondary), a section head (their stage) or whoever holds `papers.approve`.
  Nobody reviews their own paper, and approval is of the version seen.
- Secrecy: papers and bank questions are sealed with the vault key. They are not synced, and not in the console or
  admin. Every PDF made is recorded, and notices name no subject.
- Question bank: hidden from other teachers until the exam has been sat.
- PDFs: the paper and the marking scheme, with "Turn over" and "End of paper". Drafts are marked "DRAFT: NOT APPROVED".
- The print font gained Noto Sans Italic and Bold Italic.
- The new screens `teacher.question-papers` and `owner.question-papers` are in the access catalog.
- In the app (same day): the teacher's Question Papers screen, with the editor, the maths keys and a preview that
  draws the maths; the owner's screen; "Question papers to review" in My Duties for the principal, section heads and
  holders of `papers.approve`; the question bank; copying questions from and to CBT Practice; and notifications that
  open the paper. ziamath was installed on the live server on 1 January 2027, so its PDFs draw the maths.

**Question papers** (10.1), agreed on 1 January 2027, come after step 9 and before step 10: setting papers with maths
and pictures, the marking scheme, approval, the question bank and the PDF the school prints itself. Then step 10, so
the objective answer sheet can match a paper. Student ID card designs follow step 10.

**Phase 2: ordering exam papers from SkulGen Print** (10.2), after the pilot is reviewed.

**Phase 3:** memos and letterheads, then ID cards, then school files, then exercise books, registers, booklets, certificates
and other items the console adds. For any uploaded book, the school confirms it owns it or has permission.

A step is done when its tests pass, the existing suite still passes, `check` and `makemigrations --check` are clean, and
the screen works on a small phone.

### Tests that must exist

- Another school, campus or printer cannot see or download anything.
- A card that is not released cannot be ordered.
- Changing a result or design after approval does not change the frozen file.
- The app cannot set a price, score, status, approver or payment.
- Prices are right at each band edge, and old orders keep their prices.
- A repeated webhook or `request_id` has one effect. Print and subscription payments never cross.
- The QR page never shows scores, a full name or an internal id.
- Twenty subjects, a long name and long comments print without being cut.
- Names with ɓ, ɗ, ƙ, ẹ, ọ, ṣ and ị print correctly.
- Two booklets never share a serial number, including when two orders are made at once.
- Named exam sheets match the roster exactly, and a student who has left gets none.
- An order inside the package is free, and only the extra is charged.
- A replaced ID card or report card shows as replaced or cancelled when scanned.

Before launch, print one real card, scan it with a phone and check it by eye.

## 13. Decisions for the team

1. Deposit percentage, refunds, and who pays for each kind of reprint. **Reprints decided (1 January 2027): whose fault
   it was decides. The printer's mistake or damage on the way is free to the school, delivery included, and SkulGen
   recovers it from the printer; the school's own mistake is at the normal price.** The deposit and refunds are
   still open.
2. Package prices, how many exam sheets each student gets in a term, the spare percentage, and whether unused sheets carry
   over.
3. First printers and delivery areas, and whether they can make plastic ID cards.
4. Which designs are free and which need a paid plan.
5. Who may approve and pay by default: the owner only, or the administrator too? **Decided: the owner only; the owner
   may grant it to others.**
6. How a released report card is corrected. **Decided: the owner or the administrator gives a reason; the card goes back
   to draft and parents cannot see it until it is released again; any printed copy is marked replaced.**
7. How long to keep print files and exam papers.
