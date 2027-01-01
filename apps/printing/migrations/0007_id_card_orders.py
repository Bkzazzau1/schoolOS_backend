"""Plastic student ID cards from SkulGen Print, with PLACEHOLDER prices: SkulGen has not set its prices yet
(print.md 13). Every band is marked `placeholder`, so the app says the prices are not final and nobody can pay one.
Only adds: a product already there is left as it is.

A card's price depends on whether it has a back, which its design sets: the order fills in the "sides" choice itself
(`setBy: design`), and the school never picks it."""

import datetime

from django.db import migrations, models

PLACEHOLDER = "PLACEHOLDER: not a real price yet. SkulGen sets its prices (print.md 13)."
STARTS = datetime.date(2026, 12, 31)
#: (from, to) of each band.
RANGES = ((1, 499), (500, 1999), (2000, None))
#: {options key: [(price, printer's cost) in naira for each range]}
PRICES = {
    "sides=one": [(800, 480), (700, 420), (600, 360)],
    "sides=two": [(1100, 660), (1000, 600), (900, 540)],
}
OPTIONS = {"sides": {"label": "Sides", "default": "two", "setBy": "design",
                     "choices": {"one": "One side", "two": "Both sides"}}}


def add(apps, schema_editor):
    Product = apps.get_model("printing", "PrintProduct")
    Band = apps.get_model("printing", "PrintPriceBand")
    if Product.objects.filter(code="id_card").exists():
        return
    product = Product.objects.create(code="id_card", name="Plastic ID cards", kind="id_card", unit="card",
                                     minimum_quantity=1, options=OPTIONS)
    for key, bands in PRICES.items():
        for (low, high), (price, cost) in zip(RANGES, bands):
            Band.objects.create(
                product=product, options_key=key, min_quantity=low, max_quantity=high,
                unit_price_minor=price * 100, unit_cost_minor=cost * 100, setup_minor=0,
                delivery_minor=5000 * 100, rush_percent=25, currency="NGN", starts_on=STARTS, placeholder=True,
                note=PLACEHOLDER,
            )


class Migration(migrations.Migration):
    dependencies = [("printing", "0006_placeholder_exam_sheet_prices")]

    operations = [
        migrations.AlterField(
            model_name="printproduct",
            name="kind",
            field=models.CharField(
                choices=[("report_card", "Report cards"), ("exam_sheet", "Exam sheets"), ("id_card", "Plastic ID cards")],
                max_length=32,
            ),
        ),
        migrations.RunPython(add, migrations.RunPython.noop),
    ]
