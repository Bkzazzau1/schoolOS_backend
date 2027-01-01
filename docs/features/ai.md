# Feature: SkulGen AI (specification)

**Status: planned, nothing built.** Written against backend `9475244` and app `4554531`, 1 January 2027.

**A teacher picks a topic and gets a full set of exam questions, with answers and marks, ready to check and print.**

That is the first AI in SkulGen, and the only one in phase 1. Everything else waits until it works well in real schools.

## 1. Why this one first

- Every teacher sets questions every term, so it is used often and its value is easy to show.
- `apps/papers` already holds questions, checks them, has them approved by a second person and makes the PDF. AI only fills
  in a draft.
- It sends **no pupil's data** anywhere. It needs a subject, a class level and a topic.
- It leads to printed papers and answer sheets (`features/print.md`).

## 2. Rules for every AI feature, now and later

1. **AI drafts, a person decides.** AI never saves a final record, approves, releases, sends, prints or pays.
2. **AI never sets or changes a score, grade, position, attendance mark or fee.** The server works those out.
3. **AI never invents a fact about a school or person.** If the records do not say, it says so. The app's present AI
   screens already follow this; keep their tests.
4. **No pupil, parent or staff name, number, photo or contact goes to an AI company.** Section 6 says how this is enforced.
5. **Every suggestion is marked as AI** until a person accepts it, and the record keeps who accepted it.
6. **Nothing depends on AI.** With no internet, no credit or a failed provider, every screen still works by hand.
7. **The app never holds an AI key or calls an AI company.** Only the server does.

## 3. What already exists

| Part | Today |
| --- | --- |
| Question papers | `apps/papers`: content rules, sealing, approval, bank, PDF. **Built** |
| Syllabus topics | `CurriculumTopic` per class subject and term: title and description |
| Permissions | `owner.ai`, `principal.ai`, `finance.ai`, `teacher.ai`, `parent.ai` and `teacher.question-papers` |
| Proprietor, Finance and Parent AI | In the app: answers by fixed rules from real records. No model |
| Teacher and Principal AI | In the app: say plainly that no model is connected |
| Lesson plans | In the app: an offline draft, with connection points for an on-device and a cloud model |
| Paid features | `apps/billing/premium_access.py`. No AI code yet |
| Calling an AI model | Nothing |

## 4. Phase 1: the question writer

### 4.1 What the teacher does

1. Opens a draft paper and taps **Suggest questions** in a section.
2. Chooses syllabus topics, question type, how many (up to 20 at a time), difficulty, marks each, and adds a short note if
   they wish ("use naira examples").
3. Sees the suggestions as they will print, each with its answer, marking guide and any warning.
4. For each: **Add**, **Edit and add**, **Another one**, or **Remove**.
5. Saves the paper and sends it for approval as today.

Only accepted questions enter the paper, through the existing `save` call. Suggestions are never added in bulk without
being shown, and a question with a warning cannot be added until the teacher has opened it.

On a teacher's own question, also offer **Make another like this**, **Make it easier or harder**, **Write the answer and
marking guide**, and **Improve the wrong options**.

### 4.2 What it can write

All six types in `QuestionType`. Maths as TeX between `\(` and `\)`, from the list `apps/papers/markup.py` allows. Tables are
allowed. **Not pictures:** if a question needs a diagram, the suggestion says what to draw and the teacher adds it. Never
pretend there is a picture.

### 4.3 Getting the level right

- Send the class level, subject, topic title and description, term, question type and marks. Never the school's name.
- **Two curricula are in use at once.** NERDC's new curriculum started in 2025/2026 at Primary 1, Primary 4, JSS 1 and SS 1,
  and moves up a year at a time. Work out which one a class follows from its level and session, let the school change it,
  and tell the model which one applies.
- The school's own topic description comes first. Where it is empty, ask the teacher for one line on what was taught; this
  improves results more than any prompt.
- Use Nigerian English, names, places and naira. For WAEC or NECO practice, follow the general style. **Never copy past
  questions**, and never say that a question came from a past paper.

### 4.4 Checking before the teacher sees it

A wrong answer key is the worst failure, so every suggestion passes these in order:

1. **Shape.** Ask the provider for structured output, then run it through `apps/papers/content.clean()`. Anything refused is
   dropped, never repaired by guessing. Topic ids are set by the server.
2. **Completeness.** `problems()` finds nothing missing, and marks add up.
3. **Second answer.** A separate call answers the question **without seeing the key**. If the two disagree, show "Check this
   answer" with both. For plain arithmetic and algebra, compute the answer in code where possible.
4. **Objective questions.** One right option, no repeated options, and the right letter spread evenly (shuffled by the
   server, not the model).
5. **Repeats.** Compare with this paper and the teacher's visible question bank. Do this on our server; do not send the bank
   to the provider.
6. **Safety.** Suitable for the age group; no insult to any religion, tribe, region or sex.

If fewer good questions remain than were asked for, show those and say how many. Do not fill the gap with weak ones.

### 4.5 Secrecy

- Suggestions are exam material. Seal them like papers (`apps/papers/sealing.py`), and delete those not used after 7 days.
- Only the teacher who asked can open them. Never put a question in a log, notification, error report or the console.
- Choose a provider whose contract says it does not train on our data and keeps it for a short time or not at all.
- **Say it to schools plainly:** the provider's computers see a question for a moment while writing it. A school that does not
  accept this can switch AI off.

## 5. How it is built

New app: `apps/ai/`. It knows nothing about papers. `apps/papers/` registers its question writer with it, in the way
`apps/media/registry.py` works.

| Piece | Job |
| --- | --- |
| `providers/base.py` | One small interface: instructions, input and a schema in; checked JSON and token counts out |
| `providers/<name>.py` | One file per company. Keys, model names and timeouts come from environment variables |
| `providers/fake.py` | Fixed answers for tests and demos. **Tests never call a real provider** |
| `tasks/` | One file per task: version, instructions, input allow-list, output schema, limits |
| `credits.py` | Reserve, charge, refund |
| `services.py`, `views.py` | Start, read and cancel a request |
| `run_ai_jobs` | Worker, copied from `run_print_jobs` (claim, lease, backoff), with its own `Procfile` line |

**Models**

- `AiSchoolSetting`: on or off (off by default), when the owner accepted the terms, and which version.
- `AiRequest`: school, membership, task, task version, `request_id`, status, provider, model, tokens, cost, credits, error
  code, times. **No prompt and no answer in it.**
- `AiSuggestion`: request, sealed content, warnings, outcome (added, edited, removed), expiry.
- `AiCreditEntry`: an append-only list of credits given, used, refunded or bought. The balance is its sum.

**Calls** (`schools/<id>/ai/`): `GET status/`; `POST requests/`; `GET requests/<id>/`; `POST requests/<id>/cancel/`;
`POST suggestions/<id>/outcome/`. Starting a request answers at once and the app asks for the result, so a slow network never
loses work. The same `request_id` never charges twice.

**Checks on every call:** membership, `require_activity("teacher.question-papers")` and `may_set_for()` for that class subject,
AI switched on, paid plan, credits, rate limit.

**Text typed by a teacher is data, not an instruction.** Keep it apart from our instructions, limit its length, give the model
no tools, no web and no database, and trust nothing it returns until section 4.4 has passed.

**When a provider fails:** one retry, then a second provider if set, then "AI is busy, try again", with the credits returned.
A switch in the console turns off one task, one provider or all AI at once.

## 6. Children's data and the law

- Phase 1 sends no personal data. **Enforce it in code:** each task lists the fields it may send, and building the request
  fails on any other. A test checks the exact outgoing text for the school's, teacher's and pupils' names.
- A teacher could type a pupil's name into the note. Warn beside the box, and refuse when it contains a full name from that
  teacher's classes, a phone number or an email.
- Nigeria's Data Protection Act and its 2025 directive (GAID) have rules on children's data, sending data abroad, automated
  decisions and impact assessments. **Before any task uses pupil records (phase 2 on), get a data protection professional's
  advice and complete an impact assessment.** Removing a name does not by itself make a record anonymous.
- Add AI to the privacy policy and the school agreement, naming the provider, before the pilot.

## 7. Cost and packages

AI costs money on every use, so it is never unlimited.

- One credit is one question written and checked. **Show the cost before the teacher starts.** Charge only for suggestions
  that pass the checks.
- The console sets credits per package per term, and the price of more. Use placeholders until the team decides.
- Limits: per teacher per day, per school per month, and one total for SkulGen per day, which stops everything and alerts us
  (`OPS_ALERT_EMAIL`).
- New premium code: `ai_question_writer`. Keep the rule in `premium_access.py`: the Android app does not point anyone to a
  way of paying outside Google Play.
- Record the real cost of every request, and show cost per question and per school in the console. **Set prices after the
  pilot, from those numbers.**

## 8. Choosing the model

Use a ready-made model through an API. Do not train one now. Do not choose by reputation: test at least three, from two
companies or more, with the same 200 requests.

- Mathematics, English, Basic Science, Biology, Physics, Chemistry, Economics, Civic or Citizenship Studies, Hausa and
  Islamic Studies.
- Upper primary, JSS and SSS, and every question type.
- Practising teachers mark each question without knowing the model: right answer, right level, in the syllabus, clear, usable
  as it is or after a small edit.

| Measure | Needed to start the pilot |
| --- | --- |
| Answer key correct, after our checks and with no warning shown | 98% |
| Right class level and topic | 90% |
| Used with no edit or a small one | 70% |
| Time for 10 questions | under 60 seconds |

These are starting targets. Report each subject separately and **switch on only the subjects that pass**. Hausa, religious
studies and anything with diagrams may need longer. Keep the 200 requests and run them again before changing a model or an
instruction.

## 9. Build order

1. Check this document against the code and report differences. Agree the plan before the first migration.
2. `apps/ai`: interface, fake provider, settings, requests, worker, limits, credits, off switch.
3. Question writer on the server, with the checks in 4.4, using the fake provider.
4. Two real providers and the test in section 8. **Stop here for the team to see the results.**
5. App: Suggest questions, review, warnings, credits left.
6. Console: usage, cost, credits, switches.
7. Privacy policy and school terms.
8. Pilot: 3 to 5 schools for one term, free, with a limit.

### Tests that must exist

- Another school, teacher or role cannot start a request or read a suggestion.
- The outgoing text holds no school, staff or pupil name.
- AI cannot save, submit or approve a paper. Only `apps/papers` changes one.
- A reply that is broken, too long, in the wrong shape or full of instructions is refused safely.
- A disagreement between the two answers always shows a warning.
- A repeated `request_id`, a retry and a crash halfway charge once or not at all. Two requests at once cannot overspend.
- With AI off, out of credit or failing, setting a paper by hand works exactly as before.
- No question text appears in logs, notifications, the console or `AiRequest`.

## 10. After phase 1, in this order

| Phase | Feature | What must be true first |
| --- | --- | --- |
| 2 | **Report card comments.** Drafts from a pupil's subjects, grades and attendance, without the name. The teacher edits; the present comment and release steps stay | Legal advice and impact assessment done |
| 2 | **Lesson plans and notes.** Connect the cloud point already in the app; the offline draft stays | Phase 1 quality holds |
| 3 | **Ask your school.** The model only chooses which of our own reports to run, within what the person may already see. Our code works out every number | Permission tests for every report |
| 3 | **Marking objective sheets** by phone camera. This is image reading, not a language model, and can work offline | Printed sheets in use |
| 4 | **Parent assistant**, with Hausa voice later | Parents' consent, and phase 3 proven |

**Not planned:** AI that marks theory answers without a teacher, predicts which pupils will fail, judges behaviour or staff,
or chats freely with children. Each could harm a child or a job when it is wrong.

**Our own model** can come later. Ask schools for permission before using any teacher's edits to train one.

## 11. Decisions for the team

1. Budget for the model test and for the pilot.
2. Which subjects to test first.
3. Free credits per teacher in the pilot, then credits per package.
4. Who checks the 200 questions: at least two teachers per subject.
5. Who gives the data protection advice.
6. The name schools see: "SkulGen AI" is used here.
