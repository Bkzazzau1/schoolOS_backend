"""Printed report cards, with PLACEHOLDER prices: SkulGen has not set its prices yet (docs/features/print.md 13).
Every band is marked `placeholder`, so the app says the prices are not final, and nobody can pay one. Only adds:
nothing is added if the product is there already."""

import datetime

from django.db import migrations

PLACEHOLDER = "PLACEHOLDER: not a real price yet. SkulGen sets its prices (print.md 13)."

#: (paper, from, to, price per card in naira, printer's cost per card in naira)
BANDS = [
    ("standard", 1, 99, 600, 350),
    ("standard", 100, 499, 500, 300),
    ("standard", 500, None, 450, 270),
    ("premium", 1, 99, 900, 550),
    ("premium", 100, 499, 800, 480),
    ("premium", 500, None, 700, 420),
]


def add(apps, schema_editor):
    Product = apps.get_model("printing", "PrintProduct")
    Band = apps.get_model("printing", "PrintPriceBand")
    if Product.objects.filter(code="report_card").exists():
        return
    product = Product.objects.create(
        code="report_card", name="Printed report cards", kind="report_card", unit="card", minimum_quantity=1,
        options={"paper": {"label": "Paper", "default": "standard",
                           "choices": {"standard": "Standard paper", "premium": "Thick, premium paper"}}},
    )
    for paper, low, high, price, cost in BANDS:
        Band.objects.create(
            product=product, options_key=f"paper={paper}", min_quantity=low, max_quantity=high,
            unit_price_minor=price * 100, unit_cost_minor=cost * 100, setup_minor=0, delivery_minor=5000 * 100,
            rush_percent=25, currency="NGN", starts_on=datetime.date(2026, 12, 31), placeholder=True, note=PLACEHOLDER,
        )


class Migration(migrations.Migration):
    dependencies = [("printing", "0001_print_orders")]

    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
