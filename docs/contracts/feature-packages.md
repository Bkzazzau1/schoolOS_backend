# Features and packages

Decided by the owner of SkulGen on 2027-01-02. This replaces the prices by number of students (bands) from
2026-12-22.

## What is sold

A school chooses one **package**, for example Basic, Standard or Premium. Each package is:

- a set of **features**;
- a **price per student per term**, charged for at least the package's minimum number of students (50 to start
  with).

A year is three terms less 10%. A school with an `EnterpriseAgreement` pays its agreed fee instead, and has every
feature.

### The feature list

The features are listed in `apps/billing/features_list.py`. That one list feeds:

- the app's Subscription page;
- the console;
- the public website;
- the sales brochure.

Each feature names three things:

- **app screens:** `apps.access.catalog` keys;
- **kinds of saved work:** sync entity types;
- **locks:** `apps.billing.premium_access` codes.

There are three kinds of feature:

- `core`: every school has these, whatever it pays. Examples are records, the class register, scores, fees and
  receipts, and the parent app.
- `add_on`: ordered from SkulGen separately and never in a package. These are SkulGen Print, fingerprint readers
  and gate terminals.
- everything else: sold in packages.

Only features that work for a real school are listed. Demo and empty screens were left out on purpose, after a
feature-by-feature check on 2027-01-02. A screen that belongs to no feature is never hidden.

### Packages and prices

Packages and their prices are kept in the database:

- `FeaturePackage`: the code, name, summary, order, and which features it includes;
- `PackagePrice`: the price per student, the minimum number of students, `approved`, and when it applies.

They are managed in the console under **Packages** (`/console/pricing/`). A price is never edited: setting a new one
closes the current one. A price that is not `approved` is a **placeholder**. Schools see it, but nobody can pay it,
and the website and brochure show "Ask us" instead of the amount.

Migration `billing.0019` adds the three starting packages with placeholder prices of ₦300, ₦500 and ₦800.

## What a school may use (`apps.billing.packages.in_force`)

| The school | Features |
|---|---|
| has no SkulGen account, is in its free start, or is complimentary | all of them |
| has a paid bill from before packages, or an enterprise agreement | all of them |
| has a paid bill for a package | that package's features, plus the core features |
| has nothing paid after its free start | the core features only |

Nothing is enforced until `PREMIUM_ENFORCEMENT_ENABLED` is switched on. It is off on the live server. Once it is on:

- **Menus:** screens of features outside the school's package leave `effective_activities`, so the app hides them.
  The server also refuses those screens wherever it checks a screen grant. A landing screen is never taken away.
- **New work:** a sync change to an entity type of a feature outside the package is refused, with the message
  "<feature> is not in your school's SkulGen package." The message never mentions paying, because of the Android
  app's rules. Finishing what was started is never refused: a CBT draft, closing a test and pupils' attempts
  (only publishing a new test is, through its lock), and pupils handing in homework and teachers marking it (only
  setting new homework is).
- **Money tools reached without a screen grant** (`packages.require_feature`, a 403 with the same message):
  - Smart Money Collection refuses connecting a provider, switching one on (`enable`, `activate`), scheduling a
    provider switch, making a batch, and a batch's `submit`, `approve`, `start` and `retry`.
  - Direct debit refuses connecting a provider, `enable`, starting a mandate, making a debit batch, a batch's
    `submit`, `approve` and `start`, and retrying failed debits.
  - TransferVerify refuses joining an association, the phone match, sending a check and issuing a clearance.
  - Always open: looking, disabling, disconnecting, rejecting, cancelling, leaving an association, answering another
    school's check, reviewing a parent's dispute, revoking a clearance, payment callbacks, and everything a parent does.
- **Reading:** never refused. A school keeps seeing what it already entered.
- **Locks:** the five existing locks follow the package.

## Paying

`POST schools/<id>/plan/pay/` takes `{package, cadence}`. The cadence is `term`, `year` or `upgrade`:

- `term` or `year` starts now, or when the paid time ends.
- `upgrade` is offered only when moving up to a bigger package (a higher order) while paid time is left. It starts
  now and runs to the end of the paid time. The school pays the difference between the two term prices for the
  days left, capped at the whole difference (and 10% less if the paid bill was for a year).

A call with no `package` comes from an app from before packages. It pays for the package the school has now, or
else the first one.

Each bill's `metadata` records `packageCode`, `packageName`, `perStudentMinor`, `minStudents`, `chargedStudents`
and `packagePriceId`.

`GET schools/<id>/plan/` adds these fields:

- `packages`: each package with `features`, `perStudentMinor`, `minStudents`, `chargedStudents`, `approved`,
  `current` and `options`;
- `catalog`: every feature with `included` and `inPackages`;
- `inForce`;
- `enterprise`.

`options` holds the options of the school's current package, or of the first package, so that older apps still
work. `prices` is now empty.

## The website page

`website/features/index.html` (skulgen.com/features/) is written by `python manage.py write_features_page` from the
feature list, so it reads without JavaScript. In the browser it asks `public/packages/` for the packages, their
ticks and final prices, so console changes show without writing the page again. A test fails when the page in the
repo is not what the command writes. Publishing it is a separate step (website/README.md).

## Public

`GET /api/v1/public/packages/` needs no sign-in. It returns every feature, the packages and the **final prices
only**, and lets `https://skulgen.com` and `https://www.skulgen.com` read it. The website's features page
(`website/features/`) reads it.

## Not yet (left as it is)

- The automatic billing cycle (`apps/billing/cycle`, the `skulgen-billing-cycles` timer) still prices by the old
  bands. It runs only for an account with a billing schedule set up, and plans never set one up. Don't set one up
  before it is moved to packages.
