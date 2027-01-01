"""SkulGen Print packages (print.md 6, step 11), with PLACEHOLDER quantities: SkulGen has not set them yet (print.md
13). Each package is marked `placeholder`, so an order it covers has a placeholder price and nobody pays one. Only
adds: a package already there is left as it is, and a product not there yet is left out of it.

Full is Standard for now: exam papers and branded books and files come when SkulGen Print makes them."""

import django.db.models.deletion
import django.utils.timezone
import uuid
from django.conf import settings
from django.db import migrations, models


#: The products a Standard package includes, and how many a pupil each term.
STANDARD = {"report_card": 1, "answer_booklet": 10, "objective_sheet": 10, "graph_sheet": 2}
PACKAGES = [
    ("basic", "Basic", "SkulGen software. No printing is included.", 1, {}),
    ("standard", "Standard", "Software, printed report cards and customized exam sheets.", 2, STANDARD),
    ("full", "Full", "Standard, plus exam papers and branded books and files once SkulGen Print makes them.", 3,
     STANDARD),
]


def add(apps, schema_editor):
    Package = apps.get_model("printing", "PrintPackage")
    Item = apps.get_model("printing", "PrintPackageItem")
    Product = apps.get_model("printing", "PrintProduct")
    for code, name, description, position, items in PACKAGES:
        if Package.objects.filter(code=code).exists():
            continue
        package = Package.objects.create(code=code, name=name, description=description, placeholder=True,
                                         position=position)
        for product_code, per_pupil in items.items():
            product = Product.objects.filter(code=product_code).first()
            if product is not None:
                Item.objects.create(package=package, product=product, per_pupil=per_pupil)


class Migration(migrations.Migration):

    dependencies = [
        ('printing', '0007_id_card_orders'),
        ('schools', '0008_school_closure'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='PrintPackage',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('code', models.CharField(max_length=40, unique=True)),
                ('name', models.CharField(max_length=80)),
                ('description', models.CharField(blank=True, max_length=300)),
                ('placeholder', models.BooleanField(default=False)),
                ('is_active', models.BooleanField(default=True)),
                ('position', models.PositiveSmallIntegerField(default=0)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'ordering': ['position', 'name'],
            },
        ),
        migrations.AddField(
            model_name='printorder',
            name='included_quantity',
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.CreateModel(
            name='PrintSchoolPackage',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('term_id', models.CharField(max_length=128)),
                ('term_name', models.CharField(max_length=80)),
                ('session_name', models.CharField(blank=True, max_length=120)),
                ('starts_on', models.DateField()),
                ('ends_on', models.DateField()),
                ('pupils', models.PositiveIntegerField()),
                ('note', models.CharField(blank=True, max_length=300)),
                ('assigned_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('assigned_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('package', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='schools', to='printing.printpackage')),
                ('school', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='schools.school')),
            ],
            options={
                'ordering': ['school', '-starts_on'],
            },
        ),
        migrations.AddField(
            model_name='printorder',
            name='package',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='orders', to='printing.printschoolpackage'),
        ),
        migrations.CreateModel(
            name='PrintPackageItem',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('per_pupil', models.PositiveIntegerField()),
                ('package', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='items', to='printing.printpackage')),
                ('product', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='printing.printproduct')),
            ],
            options={
                'ordering': ['package', 'product__name'],
                'constraints': [models.UniqueConstraint(fields=('package', 'product'), name='print_package_item_once')],
            },
        ),
        migrations.AddConstraint(
            model_name='printschoolpackage',
            constraint=models.UniqueConstraint(fields=('school', 'term_id'), name='print_school_package_one_a_term'),
        ),
        migrations.RunPython(add, migrations.RunPython.noop),
    ]
