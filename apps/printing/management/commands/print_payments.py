"""SkulGen staff's side of print payments (print.md 7), until the console order board has it (step 8).

    print_payments waiting                                  bank transfers waiting to be checked
    print_payments proof <reference> <file>                 save a transfer's proof to a file, to look at it
    print_payments accept <reference> --by <staff email> [--note ...]
    print_payments refuse <reference> --by <staff email> --reason ...
    print_payments waive <order id> deposit|balance --by <staff email> --reason ...

--by names the SkulGen staff member (an active `is_staff` login) the order's history records.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.core.errors import Rejected
from apps.media.storage import get_storage
from apps.printing import payments
from apps.printing.constants import PaymentStatus, PROOF_MAX_BYTES
from apps.printing.models import PrintPayment
from apps.printing.services import naira


class Command(BaseCommand):
    help = "Check bank transfers for print orders, and let an order go ahead without its payment."

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True)
        actions.add_parser("waiting")
        proof = actions.add_parser("proof")
        proof.add_argument("reference")
        proof.add_argument("file")
        for name in ("accept", "refuse"):
            action = actions.add_parser(name)
            action.add_argument("reference")
            action.add_argument("--by", required=True)
            action.add_argument("--note" if name == "accept" else "--reason", default="", required=name == "refuse")
        waive = actions.add_parser("waive")
        waive.add_argument("order")
        waive.add_argument("which", choices=("deposit", "balance"))
        waive.add_argument("--by", required=True)
        waive.add_argument("--reason", required=True)

    def handle(self, *args, **options):
        action = options["action"]
        try:
            if action == "waiting":
                self._waiting()
            elif action == "proof":
                self._proof(options["reference"], options["file"])
            elif action == "accept":
                done = payments.confirm_transfer(_staff(options["by"]), options["reference"], options["note"])
                self.stdout.write(f"Accepted {done.reference}: {naira(done.amount_minor)} counts towards the order.")
            elif action == "refuse":
                done = payments.reject_transfer(_staff(options["by"]), options["reference"], options["reason"])
                self.stdout.write(f"Refused {done.reference}. The school sees why.")
            else:
                order = payments.waive(_staff(options["by"]), options["order"], options["which"], options["reason"])
                self.stdout.write(f"{order.reference}: the {options['which']} was let go ({order.state}).")
        except Rejected as error:
            raise CommandError(error.message)
        except Exception as error:  # PermissionDenied, NotFound: say it plainly
            if hasattr(error, "detail"):
                raise CommandError(str(error.detail))
            raise

    def _waiting(self):
        rows = (
            PrintPayment.objects.filter(status=PaymentStatus.AWAITING_CHECK)
            .select_related("order__school").order_by("created_at")
        )
        if not rows:
            self.stdout.write("No bank transfers are waiting to be checked.")
        for p in rows:
            self.stdout.write(
                f"{p.reference}  {p.order.reference}  {p.order.school.name}  {naira(p.amount_minor)} ({p.part})  "
                f"sent {p.created_at:%Y-%m-%d %H:%M}  order {p.order_id}" + (f"  note: {p.note}" if p.note else "")
            )

    def _proof(self, reference, path):
        payment = PrintPayment.objects.select_related("proof").filter(reference=reference).first()
        if payment is None or payment.proof is None:
            raise CommandError("There is no transfer with that reference, or it has no proof.")
        data = get_storage().read_bytes(payment.proof.storage_key, max_bytes=PROOF_MAX_BYTES)
        with open(path, "wb") as out:
            out.write(data)
        self.stdout.write(f"Saved the proof ({payment.proof.mime_type}, {len(data)} bytes) to {path}.")


def _staff(email: str):
    user = get_user_model().objects.filter(email__iexact=email.strip(), is_staff=True, is_active=True).first()
    if user is None:
        raise CommandError("There is no active SkulGen staff login with that email.")
    return user
