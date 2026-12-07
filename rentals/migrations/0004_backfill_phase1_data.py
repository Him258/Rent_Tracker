from decimal import Decimal

from django.db import migrations


def backfill_phase1_data(apps, schema_editor):
    RentPayment = apps.get_model('rentals', 'RentPayment')
    Payment = apps.get_model('rentals', 'Payment')

    year_counters = {}
    for rp in RentPayment.objects.order_by('month', 'pk'):
        updated_fields = []

        if rp.base_rent == Decimal('0.00') and rp.amount_due > Decimal('0.00'):
            rp.base_rent = max(Decimal('0.00'), rp.amount_due - rp.late_fee_applied)
            updated_fields.append('base_rent')

        if not rp.receipt_number:
            year = rp.month.year
            prefix = f'RT-{year}-'
            if year not in year_counters:
                existing = (
                    RentPayment.objects.filter(receipt_number__startswith=prefix)
                    .order_by('-receipt_number')
                    .values_list('receipt_number', flat=True)
                    .first()
                )
                last_num = 0
                if existing:
                    try:
                        last_num = int(existing.rsplit('-', 1)[-1])
                    except ValueError:
                        last_num = 0
                year_counters[year] = last_num
            year_counters[year] += 1
            rp.receipt_number = f'{prefix}{year_counters[year]:04d}'
            updated_fields.append('receipt_number')

        if updated_fields:
            rp.save(update_fields=updated_fields)

        if rp.amount_paid > Decimal('0.00') and not Payment.objects.filter(rent_payment=rp).exists():
            Payment.objects.create(
                rent_payment=rp,
                amount=rp.amount_paid,
                date=rp.paid_on or rp.month,
                mode=rp.payment_mode or 'Cash',
                note=rp.note or '',
            )


class Migration(migrations.Migration):

    dependencies = [
        ('rentals', '0003_rentpayment_base_rent_rentpayment_electricity_amount_and_more'),
    ]

    operations = [
        migrations.RunPython(backfill_phase1_data, migrations.RunPython.noop),
    ]
