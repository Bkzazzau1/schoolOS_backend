# Contract: SkulGen Print orders

**Status: built on the server (SkulGen Print, phase 1 step 6). The app's screens are step 9; payment is step 7;
printers and the console are step 8.** Prices are placeholders until SkulGen sets real ones (`docs/features/print.md`
section 13).

A school orders printed report cards from SkulGen. The server counts the pupils, checks each card, prices the order and
makes the files the printer will print. The app shows these and sends the school's choices. It never sends a price, a
quantity, a state or an approver.

Code: `apps/printing/`. Orders are not synced records: every call below needs a connection.

## Who may

| Person | May |
| --- | --- |
| Proprietor | Everything: prepare, approve, cancel |
| Administrator | Prepare and follow orders. Approve only with the duty `printing.approve` |
| Principal | Prepare orders only with the duty `printing.order`, and only for secondary classes |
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
| `GET products/` | | What can be ordered: `code`, `name`, `unit`, `minimumQuantity`, `options`, `prices` (with the default choices) and `pricesByOptions` (every combination, keyed like `paper=premium`) |
| `GET orders/` | | The school's orders, newest first (summaries) |
| `POST orders/` | `requestId`, `product`, `termId`, `classIds`, `options?`, `rush?`, `note?` | A new draft. The same `requestId` again returns the same order (200, not 201) |
| `GET orders/<id>/` | | One order in full |
| `POST orders/<id>/change/` | any of `classIds`, `options`, `rush`, `note` | Changes a draft, then checks it again |
| `POST orders/<id>/check/` | | Checks a draft's pupils again (after a fix) |
| `POST orders/<id>/leave-out/` | `studentId`, `reason` | Leaves a pupil out on purpose. A reason is required |
| `POST orders/<id>/include/` | `studentId` | Puts them back |
| `POST orders/<id>/submit/` | | Sends the draft for approval. The files are made in the background |
| `POST orders/<id>/return/` | `reason?` | Back to draft, to change it |
| `POST orders/<id>/approve/` | `expectedTotalMinor` | Approves the files and the price the person saw |
| `POST orders/<id>/cancel/` | `reason` | Cancels, saying why |
| `GET orders/<id>/files/<file id>/` | | One file, as a PDF |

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
            "depositMinor": 1480000, "placeholder": true, "final": false},
  "check": {"problems": 0, "leftOut": 1, "pupils": [
    {"studentId": "…", "name": "Amina Bello", "admissionNumber": "ADM-0001", "classId": "…",
     "className": "Primary 5A", "problems": [], "leftOut": false, "leftOutReason": "", "leftOutBy": "",
     "copyReplaced": false}]},
  "files": {"status": "ready", "error": "", "items": [
    {"id": "…", "classId": "…", "className": "Primary 5A", "part": 1, "parts": 1, "copies": 40, "pages": 40,
     "byteSize": 812345}]},
  "createdBy": "…", "submittedBy": "…", "submittedAt": "…", "approvedBy": "", "approvedAt": null,
  "events": [{"action": "submitted", "from": "draft", "to": "awaiting_approval", "by": "…", "at": "…", "reason": ""}],
  "may": {"change": false, "submit": false, "returnToDraft": true, "approve": true, "cancel": true}
}
```

**Amounts** are whole kobo, as everywhere else. Some fields need care:

- `price` is worked out afresh while the order is a draft or waiting for approval.
- After approval, `price` is the price copied onto the order, with `final: true`.
- `placeholder: true` means SkulGen has not set real prices. The app must say the price is not final. Nobody can pay a
  placeholder price.

**Pupils and problems.** `problems` lists each pupil's problems as `{code, message}`. The codes are:

| Code | Meaning |
| --- | --- |
| `no_released_card` | The pupil has no released card for the term |
| `missing_scores` | A subject has no score |
| `missing_comments` | The class teacher's or the head's comment is empty |
| `missing_photo` | No passport photograph, and the section's design shows one |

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
copy is no longer the current card, and the app should say so. A reprint is a new order (later steps).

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
| -> cancelled | `cancel` |

- The school may cancel until printing starts.
- Before approval, whoever prepares orders may cancel. After approval, only whoever may approve.
- Payment (step 7) moves an order from `awaiting_payment` to `confirmed`.

## On the server

- **Prices.** Each price band is for one product, one set of choices and a quantity range, from a start date. The list
  in force is the bands with the latest start date. The total is calculated like this:
  - subtotal: unit price × quantity, plus setup
  - rush (when asked for): a percentage of the subtotal
  - total: subtotal + rush + delivery − discount
  - deposit: `PRINT_DEPOSIT_PERCENT` of the total (default 50, a placeholder), rounded up to the kobo
- **Printer's cost.** It is stored beside each price and on the order, and never sent to a school.
- **Who changes prices.** Bands and products are edited by SkulGen staff in the Django admin (the console in step 8).
  The placeholder list is added by migration `printing.0002`.
- **The files** are made by `manage.py run_print_jobs --loop` (its own `Procfile` line, `worker_print`). This needs
  `pypdf` and WeasyPrint.
- **The switch.** `manage.py print_orders <school id> on|off` turns ordering on or off for a school, until the console
  has a switch.
