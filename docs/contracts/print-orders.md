# Contract: SkulGen Print orders

**Status: built on the server (SkulGen Print, phase 1 steps 6 to 8: orders, paying for them, then printers,
delivery and the console), and in the app (step 9); exam sheets can be ordered too (step 10, see Exam sheets
below).** Prices are placeholders until SkulGen sets real ones
(`docs/features/print.md` section 13), and nobody can pay a placeholder price.

A school orders printed report cards from SkulGen. The server counts the pupils, checks each card, prices the order and
makes the files the printer will print. The app shows these and sends the school's choices. It never sends a price, a
quantity, a state or an approver.

Code: `apps/printing/`. Orders are not synced records: every call below needs a connection.

## Who may

| Person | May |
| --- | --- |
| Proprietor | Everything: prepare, approve, pay, cancel, confirm delivery, report a problem |
| Administrator | Prepare and follow orders. Approve only with the duty `printing.approve`; pay only with `printing.pay` |
| Finance officer (`accountant`) | Only with the duty `printing.pay`: see approved orders and pay them. Never the pupils, the files or the history |
| Principal | Prepare orders only with the duty `printing.order`, and only for secondary classes. Never pays |
| Anyone else | Nothing (403) |

- The owner gives these duties in Jobs & Delegation, like the finance duties.
- The owner and the administrator also need their SkulGen Print screen (`owner.printing`, `administrator.printing`).
- Someone limited to one campus sees, and orders for, only that campus's classes. An order for classes they may not
  see is "not found" to them.
- Nothing works until SkulGen turns printing on for the school. Every call then answers
  `403 {"code": "print_not_open"}`.

Add `?membership=<id>` to every call, as elsewhere.

## Endpoints

All are under `/api/v1/schools/<school id>/printing/`.

| Call | Body | Does |
| --- | --- | --- |
| `GET products/` | | What can be ordered: `code`, `name`, `kind` (`report_card` or `exam_sheet`), `unit`, `minimumQuantity`, `options`, `prices` (with the default choices) and `pricesByOptions` (every combination, keyed like `paper=premium`). A choice with `setBy: "design"` is filled in by the server, never picked |
| `GET packages/` | | The school's SkulGen Print packages, the latest term first (see Packages) |
| `GET sheets/suggestion/?termId=&classIds=a,b&sheetsEach=` | | How many exam sheets to order for these classes (see Exam sheets). Only for whoever prepares orders |
| `GET orders/` | | The school's orders, newest first (summaries) |
| `POST orders/` | `requestId`, `product`, `termId`, `classIds`, `options?`, `rush?`, `note?` (exam sheets: see Exam sheets) | A new draft. The same `requestId` again returns the same order (200, not 201) |
| `GET orders/<id>/` | | One order in full |
| `POST orders/<id>/change/` | any of `classIds`, `options`, `rush`, `note` (exam sheets also `quantity`, `section`, `subject`, `perSubject`, `copies`) | Changes a draft, then checks it again |
| `POST orders/<id>/check/` | | Checks a draft's pupils again (after a fix) |
| `POST orders/<id>/leave-out/` | `studentId`, `reason` | Leaves a pupil out on purpose. A reason is required |
| `POST orders/<id>/include/` | `studentId` | Puts them back |
| `POST orders/<id>/submit/` | | Sends the draft for approval. The files are made in the background |
| `POST orders/<id>/return/` | `reason?` | Back to draft, to change it |
| `POST orders/<id>/approve/` | `expectedTotalMinor` | Approves the files and the price the person saw |
| `POST orders/<id>/withdraw-approval/` | `reason?` | Takes back an approval nothing was paid on: the order waits for approval again |
| `POST orders/<id>/cancel/` | `reason` | Cancels, saying why |
| `GET orders/<id>/files/<file id>/` | | One file, as a PDF |
| `POST orders/<id>/pay/` | `method`, `part?`, `proofAssetId?`, `note?` | Starts paying (see Paying). 201, with the new payment as `startedPayment` |
| `POST orders/<id>/payments/<payment id>/check/` | | After coming back from Paystack: the server asks Paystack whether it was paid |
| `POST orders/<id>/confirm-delivery/` | `note?` | It arrived: `dispatched` to `delivered` |
| `POST orders/<id>/report-problem/` | `kind`, `description`, `photoAssetId?` | Something was wrong with what came (see Delivery) |
| `POST orders/<id>/reprint/` | `requestId`, `studentIds` or `quantity`, `note?` | Reprints the school's own mistake: returns the new draft (see Reprints) |

- `termId` and `classIds` are the server's ids, the same ones the report card screens use (`termId` on a card, and the
  class id compiling uses).
- `options` holds the product's choices, e.g. `{"paper": "premium"}`. A choice left out takes its default.

Every call that acts returns the order in full.

**Refusals** are `422 {"code", "message"}`. The message can be shown as it is. The codes are:

| Code | Meaning |
| --- | --- |
| `rejected` | Anything not allowed or not valid |
| `not_ready` | Pupils still have problems, or the files are not ready |
| `no_price` | The price list has no price for this quantity |
| `files_out_of_date` | A card changed after the files were made. Return to draft and send again |
| `price_changed` | The price is not what the person saw. Show the new one and ask again |

Paying adds these:

| Code | Meaning |
| --- | --- |
| `not_payable` | The order is not approved, or is past paying (closed, cancelled, on hold) |
| `placeholder_price` | The price is a placeholder. Nobody pays it: when real prices come, take the approval back and approve again |
| `paid` | Nothing is left to pay; or, for `cancel` and `withdraw-approval`, money has already been paid (ask SkulGen) |
| `awaiting_check` | A bank transfer is waiting for SkulGen to check it |
| `deposit_paid` | `part: "deposit"` asked for, but the deposit is already paid |
| `online_unavailable` | SkulGen's Paystack is not switched on yet |
| `transfer_unavailable` | SkulGen's account for transfers is not set yet |
| `no_email` | Paystack needs an email for the receipt: the person's, or else the school's |
| `proof_not_ready` | The proof upload is still being checked by the media service. Try again in a moment |
| `paystack_error` | Paystack refused or could not be reached. The message says why |

## An order

```json
{
  "id": "…", "reference": "PR-00001", "state": "awaiting_approval", "stateLabel": "Waiting for approval",
  "product": "report_card", "productName": "Printed report cards",
  "term": {"id": "…", "name": "First Term", "session": "2026/2027"},
  "classes": [{"id": "…", "name": "Primary 5A"}],
  "quantity": 41, "rush": false, "options": {"paper": "standard"}, "note": "",
  "price": {"currency": "NGN", "quantity": 41, "unitPriceMinor": 60000, "setupMinor": 0, "deliveryMinor": 500000,
            "rushMinor": 0, "discountMinor": 0, "totalMinor": 2960000, "depositPercent": 50,
            "depositMinor": 1480000, "placeholder": true, "final": false,
            "includedQuantity": 0, "chargedQuantity": 41, "package": null, "free": false},
  "check": {"problems": 0, "leftOut": 1, "pupils": [
    {"studentId": "…", "name": "Amina Bello", "admissionNumber": "ADM-0001", "classId": "…",
     "className": "Primary 5A", "problems": [], "leftOut": false, "leftOutReason": "", "leftOutBy": "",
     "copyReplaced": false}]},
  "files": {"status": "ready", "error": "", "items": [
    {"id": "…", "classId": "…", "className": "Primary 5A", "part": 1, "parts": 1, "copies": 40, "pages": 40,
     "byteSize": 812345}]},
  "createdBy": "…", "submittedBy": "…", "submittedAt": "…", "approvedBy": "", "approvedAt": null,
  "paidMinor": 0, "balanceMinor": 0,
  "payment": {"paidMinor": 0, "depositDueMinor": 0, "balanceMinor": 0, "depositWaived": false, "balanceWaived": false,
              "online": true, "transfer": null, "blocked": "not_payable", "blockedMessage": "…", "items": []},
  "events": [{"action": "submitted", "from": "draft", "to": "awaiting_approval", "by": "…", "at": "…", "reason": ""}],
  "delivery": null, "problem": null,
  "timing": {"arrivesAbout": "2027-01-12", "termEndsOn": "2026-12-18", "orderBy": "2026-12-04", "afterDeadline": true,
             "mayArriveAfterTermEnds": true},
  "reprint": null, "reprints": [],
  "may": {"change": false, "submit": false, "returnToDraft": true, "approve": true, "withdrawApproval": false,
          "pay": false, "confirmDelivery": false, "reportProblem": false, "cancel": true, "reprint": false,
          "pupils": false}
}
```

Someone who only pays (see Who may) gets the same order without `check`, `files`, `events` or `submittedBy`.

**Amounts** are whole kobo, as everywhere else. Some fields need care:

- `price` is worked out afresh while the order is a draft or waiting for approval.
- After approval, `price` is the price copied onto the order, with `final: true`.
- `placeholder: true` means SkulGen has not set real prices. The app must say the price is not final. Nobody can pay a
  placeholder price (`payment.blocked` is `placeholder_price`).
- `includedQuantity` is how many of the order the school's package covers, free; `chargedQuantity` is the rest, at
  `unitPriceMinor` each. `package` names it (`{name, term, session, placeholder}`), or is `null` when the school has no
  package for the term or it does not include this product. A package with placeholder quantities makes the price a
  placeholder.
- `free: true` is a reprint at SkulGen's cost: everything is 0, delivery too, it is never a placeholder, and it is
  confirmed as soon as it is approved.

**When it arrives.** `timing.arrivesAbout` is the day it should arrive, or `null` when SkulGen cannot say (no printer
with a daily capacity, or it has arrived, is held or has a problem open). Before a printer has it: 2 days to pay and
give it out, the copies waiting at every printer's daily capacity together, then the days on the road. Once a printer
has it: the day it must go out by, then the road. Once sent out: the day it went, then the road.

**The deadline.** SkulGen sets one number of days: an order for a term should be approved that many days before the
school's term ends (`orderBy`, counted from `termEndsOn`, the term's end when the order was last checked). One
approved later is not refused. `afterDeadline` says it is (or, before approval, would be), and
`mayArriveAfterTermEnds` that the estimate falls after the term ends: the app warns the school. SkulGen's board flags
it until it is delivered. An order with no term (blank exam sheets) has no deadline.

## Packages

SkulGen staff give a school a package for one of its terms in the console (Print, Packages), once the school has paid
SkulGen for it. The app only shows it, and never sells it or shows its price.

`GET packages/` gives `{"packages": [...]}`, the latest term first, each:

```json
{"id": "…", "code": "standard", "name": "Standard", "description": "…", "placeholder": true,
 "term": {"id": "…", "name": "First Term", "session": "2026/2027"}, "startsOn": "2026-09-08", "endsOn": "2026-12-18",
 "pupils": 240,
 "items": [{"product": "report_card", "name": "Printed report cards", "unit": "card", "perPupil": 1,
            "included": 240, "used": 120, "left": 120}]}
```

- `included` is `perPupil` × `pupils`. `used` counts the approved orders of the term that are not cancelled; `left` is
  the rest, never below nothing.
- An order with a term uses that term's package, even once the term has ended. One with no term (blank exam sheets)
  uses the package whose term holds the day it is priced.
- An order uses what is left first. Only the extra is charged, and setup only when something is. Delivery is always
  charged. Rush is a percentage of the whole order's printing, the part the package covers too.
- Approving takes the share and locks the package, so two approvals cannot both use the last of it. Taking the
  approval back, or cancelling, gives it back. If what is left changed since the price was shown, approving is refused
  with `price_changed`.
- What is left at the end of the term is lost: nothing carries over.

**Pupils and problems.** `problems` lists each pupil's problems as `{code, message}`. The codes are:

| Code | Meaning |
| --- | --- |
| `no_released_card` | The pupil has no released card for the term |
| `missing_scores` | A subject has no score |
| `missing_comments` | The class teacher's or the head's comment is empty |
| `missing_photo` | No passport photograph, and the section's design shows one |
| `not_at_school` | Plastic ID cards only: not a pupil at the school now (or not one this person may print for) |

Each problem is fixed (then `check`) or the pupil is left out with a reason. `submit` is refused while any remain.

**Files.** `files.status` is one of these:

| Status | Meaning |
| --- | --- |
| `none` | Not made yet |
| `making` | In the background (usually under a minute, longer for a big order) |
| `ready` | Made |
| `failed` | Could not be made |

When files cannot be made, the order goes back to draft. The reason is in `files.error` and in the history, and the
history shows "SkulGen" as who did it. That happens when a card is reopened while the files are made, or when the
work fails every time it is tried.

Each file is one class's cards in the class's order, split into parts only when a file would pass 20 MB. The pages
are the very copies the report cards' QR codes check.

**After approval.** `copyReplaced: true` means a pupil's card was reopened for correction after approval. The printed
copy is no longer the current card, and the app should say so. A reprint is a new order (later steps). For plastic ID
cards it means the pupil's card in the files was cancelled since.

**Exam sheets** (print.md 5, step 10). The four exam sheet products (`answer_booklet`, `answer_sheet`,
`objective_sheet`, `graph_sheet`) print in the school's published design for them (`docs/contracts/design-format.md`).
A new order's body is `requestId`, `product`, `sheetKind`, then:

| `sheetKind` | Also | The quantity |
| --- | --- | --- |
| `blank` | `quantity` (1 to 20000), `section?` (whose design; "" for the school's), `subject?` (printed on every sheet) | What the school asks for |
| `extra` | as `blank`; only for `answer_sheet` (extra sheets, from the answer sheet's design) | What the school asks for |
| `named` | `termId`, `classIds`, `copies?` (sets each, 1 to 3), and `subject?` or `perSubject: true` (one set for each of the class's subjects, each with its subject printed) | Each pupil's sets, counted by the server |

- A named order's pupils are the classes' rosters for the term (active enrolment only), in `check.pupils`: a pupil who
  has left gets none, and one can be left out on purpose, with a reason, like a report card order. Nothing of a report
  card stops a sheet, so `problems` is always empty. Whoever may order a class's report cards may order its sheets.
- A booklet's price is for its pages, which its design sets: the server fills in `options.pages` itself. Classes whose
  booklet designs have different pages are refused together: order each section's classes on their own.
- The order has `unit` (`booklet`, `sheet`) and `sheet`: `{"kind", "section", "subject", "perSubject", "copies",
  "firstNumber", "lastNumber"}`. Report card orders have `sheet: null`.
- Every booklet has its own number, from the school's run shared with its downloads, so no two booklets share one.
  They are given when the files are made, in the files' order, and kept if the files are made again with as many
  booklets. `firstNumber` and `lastNumber` are "" until then.
- Each file also has `runs` (how many times the printer prints it: a blank order of sheets is one copy printed
  `quantity` times), `firstNumber` and `lastNumber` (its booklets), and `contents`: `print`, or `labels` for the
  booklet order's pack labels (one for each pack of 50, a placeholder size, saying its numbers, with spaces for the
  school to write how many were used, spoiled and returned). A named order has one file a class; a large class or
  blank order is split into parts of at most 2000 pages.
- `sheets/suggestion/` answers `{"term", "classes": [{"id", "name", "pupils", "subjects"}], "pupils", "sheetsEach",
  "sparePercent", "spare", "quantity", "placeholder"}`: pupils x subjects (at least 1) x sheets each, plus the spare
  (`PRINT_SHEET_SPARE_PERCENT`, 10 until SkulGen sets it; `placeholder: true` until then), rounded up. The school can
  change it.

**Plastic ID cards** (product `id_card`, kind `id_card`, unit `card`). PVC cards in the school's published ID card
design (`docs/contracts/design-format.md`, "Student ID card settings"). A new order's body is the same as a report
card order's: `requestId`, `product`, `termId`, `classIds`, `rush?`, `note?`.

- The pupils are the classes' lists for the term, in `check.pupils`. Their problems are `missing_photo` (when the
  design shows a photograph) and `not_at_school`; each is fixed or the pupil left out, as on a report card order.
- The order is refused (422) while a class's design has no expiry date still to come (the message says which), or when
  the classes' designs differ on printing a back: order each section's classes on their own.
- A card's price is for its sides, which its design sets: the server fills in `options.sides` (`one`, or `two` when
  the card has a back) itself. The school never picks it.
- When the files are made, each pupil's card is issued with its own QR code as **not valid yet**: scanning it says
  so. Each class has one file (in parts of at most 100 cards), one side a page with 3 mm of bleed: each card's front,
  then its back. A pupil who can no longer get a card, or a design that changed its back or passed its date, sends the
  order back to draft with the reason in `files.error`.
- When the school says the order arrived (`confirm-delivery`, or SkulGen marks it delivered), its cards become valid,
  and each pupil's other cards (a paper card printed meanwhile, say) show "replaced". When the order goes back to draft
  or is cancelled, its cards are cancelled and the pupils' own cards stay as they were. An order closed after a
  problem with nothing delivered leaves its cards not valid: SkulGen reprints them.
- Every order now has `kind`: `report_card`, `exam_sheet` or `id_card`.

`may.pupils` (check again, leave a pupil out, put one back) is new: an older app reads `may.change` for
these.

**`may`** says what the person may do now, so the app shows only those buttons. The server checks again on every call.

## States

    draft -> awaiting_approval -> awaiting_payment -> confirmed -> assigned -> in_production
          -> quality_check -> dispatched -> delivered -> closed
    side: cancelled, on_hold, disputed

`apps/printing/states.py` holds every allowed move and who makes it. Step 6 uses these:

| Move | Call |
| --- | --- |
| draft -> awaiting_approval | `submit` |
| awaiting_approval -> draft | `return`, or the server when the files cannot be made |
| awaiting_approval -> awaiting_payment | `approve` |
| awaiting_payment -> awaiting_approval | `withdraw-approval`, while nothing is paid |
| awaiting_payment -> confirmed | the server, when the deposit is in (at once when no deposit is due); or SkulGen staff letting the deposit go |
| -> cancelled | `cancel` |

- The school may cancel until printing starts, and only while nothing is paid. Once money is in, only SkulGen cancels,
  so it can be returned.
- Before approval, whoever prepares orders may cancel. After approval, only whoever may approve.
- Whoever moves the order, it is confirmed only once the deposit is paid, and sent out (`dispatched`) only once all of
  it is paid, unless SkulGen staff let the payment go, saying why.

Step 8 adds the rest. The school sees these states and their history but makes only the last two moves:

| Move | Who |
| --- | --- |
| confirmed -> assigned | SkulGen staff give it to a printer |
| assigned -> confirmed | the printer declined, or SkulGen took it back |
| assigned -> in_production -> quality_check -> dispatched | the printer (or SkulGen for them) |
| dispatched -> delivered | `confirm-delivery`, or SkulGen for a school that phoned |
| dispatched or delivered -> disputed | `report-problem` |
| disputed -> closed, delivered -> closed | SkulGen staff |
| -> on_hold, and back to where it was | SkulGen staff, with a reason the school sees |
| -> cancelled | SkulGen staff, at any time before it is closed, with a reason the school sees |

In the history, everything a printer did shows as `"by": "SkulGen"`, and the reasons a printer gave SkulGen (accepting,
declining, a job taken back, the quality check) are `""`. The school buys from SkulGen: it is never told which
printer made its cards.

## Delivery

`delivery` is `null` until the order is given to a printer, then:

```json
{"dueOn": "2027-01-20", "dispatchedAt": null, "carrier": "", "tracking": "", "note": "", "deliveredAt": null}
```

- `dueOn` is the day it must go out by. `carrier`, `tracking` and `note` come once it is sent out.
- `may.confirmDelivery` while it is on its way. `confirm-delivery` takes an optional `note`.
- `may.reportProblem` once it is on its way or delivered, while no problem is open. `report-problem` takes `kind`, one
  of `missing`, `damaged`, `wrong`, `late`, `other`, and `description` (required, up to 2000 characters), and
  optionally `photoAssetId`: a photo of what was wrong. Make it first with `POST media/assets/` `ownerType:
  "print_order_problem"`, `ownerId: <order id>`, `category: "print_problem_photo"` (a JPEG or PNG, up to 8 MB), then
  upload and complete it. It is allowed only while a problem may be reported. While the media service is still
  checking it, `report-problem` answers 422 `photo_not_ready`: wait a moment and send it again. Only SkulGen staff open it, in the
  console; the printer never sees it.
- Both are for whoever prepares or approves the school's orders. Someone who only pays cannot.

`problem` is `null`, or the latest one reported:

```json
{"kind": "missing", "kindLabel": "Some are missing", "description": "…", "status": "open", "outcome": "",
 "outcomeLabel": "", "resolution": "", "raisedBy": "…", "raisedAt": "…", "resolvedAt": null, "hasPhoto": true}
```

SkulGen answers it in the console: `status` becomes `resolved`, `outcome` is one of `resolved`, `reprint`, `refund`,
`no_action`, `resolution` says what SkulGen did, and the order is closed. When it is `reprint`, the reprint is a new
order (see Reprints).

## Reprints

A reprint is a new order linked to the one it reprints. Whose fault it was decides who pays:

- **The printer's mistake, or damage on the way:** report a problem. SkulGen makes the reprint in the console, free
  to the school, delivery included. It appears in the school's orders as a draft with `price.free: true`, made in the
  name of whoever made the order reprinted (the owner, if they no longer prepare orders).
- **The school's own mistake** (a wrong name, a card approved with a mistake): the school makes the reprint itself, at
  the normal price, as a new order. The term's package counts as for any order.

`POST orders/<id>/reprint/` (whoever prepares orders, when `may.reprint`: the order has arrived, is closed, or has a
problem open) takes `requestId` (the same one twice makes one reprint) and either `studentIds`, the pupils to reprint
(each must have been printed in the order), or, for blank and extra exam sheets, `quantity`; and `note?`. It answers
with the new draft.

A reprint starts with the same product, term, classes and choices, and holds only the pupils chosen: the others are
not in it at all. It cannot be changed (`may.change` is false and `change` answers 422: cancel it and make another),
but it is checked again, and a chosen pupil left out and put back, as in any draft (`may.pupils`). It is checked,
sent and approved like any order, so the school sees the files before anything is printed.

On a reprint, `reprint` is `{"of": {"id", "reference"}, "reason", "reasonLabel", "free"}`, with `reason` one of
`printer_error`, `school_error`, `delivery_damage`. On any order, `reprints` lists the reprints made of it:
`[{"id", "reference", "state", "stateLabel", "free"}]`. The orders list marks one with `isReprint`.

## Paying

`POST orders/<id>/pay/` with:

- `method`: `"paystack"` or `"transfer"`.
- `part`: `"deposit"` (what is due before confirming) or `"full"` (everything still owed). Left out, it is the deposit
  while that is due, and everything still owed after.
- For a transfer, `proofAssetId` (and `note?`, such as the payer's name).

The server sets the amount from the approved price. The app never sends one, and anything it sends is ignored.

**Online.** `startedPayment.checkoutUrl` (and `accessCode`) is SkulGen's Paystack checkout for exactly what is due.
Open it; afterwards Paystack tells the server, and the app calls `payments/<id>/check/` to see it at once. Tapping pay
again within 30 minutes returns the same checkout; asking for a different part closes the old one. A checkout closed
and then paid anyway still counts.

**By bank transfer**, when `payment.transfer` is not null (`{bank, accountName, accountNumber, narration}`; put the
narration, the order's reference, on the transfer):

1. Upload the proof as a media file: `POST /api/v1/schools/<id>/media/assets/` with `ownerType: "print_order_payment"`,
   `ownerId: <order id>`, `category: "print_payment_proof"`, then upload and complete it as for any media file. A PDF,
   JPEG or PNG, at most 10 MB. Only whoever may pay can upload one, and only while something is left to pay.
2. `POST orders/<id>/pay/` with `method: "transfer"` and `proofAssetId`. The payment is `awaiting_check` until SkulGen
   staff accept it (it counts) or refuse it (`problem` says why, and the school may pay again). Nothing else can be
   paid meanwhile.

**A payment** in `payment.items` (newest first):

```json
{"id": "…", "reference": "skp-…", "method": "paystack", "part": "deposit", "status": "pending",
 "statusLabel": "Waiting for the payment", "amountMinor": 310000, "currency": "NGN",
 "checkoutUrl": "https://checkout.paystack.com/…", "accessCode": "…", "hasProof": false, "note": "",
 "problem": "", "by": "…", "createdAt": "…", "paidAt": null}
```

`status` is one of `initialized`, `pending`, `awaiting_check`, `succeeded`, `failed`, `cancelled`, `rejected`. Only
`succeeded` counts. `checkoutUrl` is given only while the checkout is open.

**What is owed.** `payment.depositDueMinor` is what is still due before confirming; `payment.balanceMinor` (also
`balanceMinor` on summaries) is everything still owed. `depositWaived` and `balanceWaived` mean SkulGen let that part go
for now; a balance let go is still owed, and can still be paid. `payment.blocked` says why the order cannot be paid
now (one of the codes above, or `""`).

## On the server

- **Prices.** Each price band is for one product, one set of choices and a quantity range, from a start date. The list
  in force is the bands with the latest start date. The total is calculated like this:
  - the band: the one for the whole quantity, the part the package covers too
  - subtotal: unit price × what is charged (the quantity less what the package covers), plus setup when anything is
  - rush (when asked for): a percentage of unit price × the whole quantity, plus setup
  - total: subtotal + rush + delivery − discount
  - deposit: `PRINT_DEPOSIT_PERCENT` of the total (default 50, a placeholder), rounded up to the kobo
- **Printer's cost.** It is stored beside each price and on the order, and never sent to a school.
- **Who changes prices.** Bands and products are edited by SkulGen staff in the Django admin (the console in step 8).
  The placeholder list is added by migration `printing.0002` (exam sheets `0006`, plastic ID cards `0007`: ₦800,
  ₦700 and ₦600 a one-sided card from 1, 500 and 2000; ₦1,100, ₦1,000 and ₦900 a two-sided one; ₦5,000 delivery).
- **Packages** (step 11) are SkulGen's catalogue (`PrintPackage`, changed in the Django admin) and each school's
  package for a term (`PrintSchoolPackage`, given in the console). Migration `printing.0008` adds Basic (no printing),
  Standard and Full, with placeholder quantities: a report card, 10 answer booklets, 10 objective answer sheets and 2
  graph sheets a pupil each term. Full is Standard until SkulGen Print makes exam papers and branded books.
- **Reprints** (`apps/printing/reprints.py`, migration `printing.0011` adds `reprint_pupils`). SkulGen staff make
  them on the console's order page: the reason, the pupils (or a number of sheets) and a note. The order reprinted is
  recorded (`reprint_made`) and the reprint's cost to SkulGen stays on it, to recover from the printer. The board
  flags a free reprint until it is closed.
- **The deadline and delivery days** (`PrintServiceSetting`, migration `printing.0010`: 14 and 3 until SkulGen changes
  them) are set on the console's Print board. `apps/printing/timing.py` works out the estimate and the deadline.
- **The files** are made by `manage.py run_print_jobs --loop` (its own `Procfile` line, `worker_print`). This needs
  `pypdf` and WeasyPrint.
- **The switch.** SkulGen staff turn ordering on or off for a school on the console's Print board (or
  `manage.py print_orders <school id> on|off`).
- **Printers** (step 8) are partner businesses with their own logins, never `is_staff` and never a school member. They
  use the portal at `/printer/` (`PRINTER_PORTAL_URL`) and see no prices, margins or pupils. They open the files only
  while their job is being worked on, through signed links that last 10 minutes, and every opening, theirs or SkulGen
  staff's, is recorded (`PrintFileDownload`).
- **Payments** (`apps/printing/payments.py`) are `PrintPayment` records, never subscription payments or school fees.
  Online payments go through SkulGen's own Paystack account (`PAYSTACK_SECRET_KEY`). Their references start `skp-`
  (transfers `skt-`), and the Paystack webhook (`/api/v1/billing/webhooks/paystack/`) sends those to print orders only
  (`apps/billing/payment_routes.py`). A subscription bill's `sos-` reference never reaches print orders, and a print
  payment never reaches a subscription bill. The webhook's signature is checked, and the same message twice counts once.
  Each payment's status, amount, currency and reference are checked against what was asked: one that does not match is
  marked failed and recorded in the order's history (`payment_mismatch`), never counted.
- **Settings.** `PRINT_DEPOSIT_PERCENT` (50); `PRINT_PAYSTACK_CALLBACK_URL` (where Paystack sends the payer back); and
  `PRINT_TRANSFER_BANK`, `PRINT_TRANSFER_ACCOUNT_NAME`, `PRINT_TRANSFER_ACCOUNT_NUMBER` (transfers are offered only when
  all three are set).
- **SkulGen staff** check transfers, and let a payment go, with `manage.py print_payments` until the console has it:
  `waiting`, `proof <reference> <file>`, `accept <reference> --by <staff email>`, `refuse <reference> --by … --reason …`,
  and `waive <order id> deposit|balance --by … --reason …`. Each is recorded in the order's history with the staff
  member. Money paid on an order after it was cancelled, or more than its total, is recorded (`paid_after_cancel`,
  `overpaid`) for SkulGen to return.
