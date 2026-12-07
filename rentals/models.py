import builtins
from decimal import Decimal
from urllib.parse import quote

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


PAYMENT_MODE_CHOICES = [
    ('Cash', 'Cash'),
    ('UPI', 'UPI'),
    ('Bank Transfer', 'Bank Transfer'),
    ('Cheque', 'Cheque'),
]


class Property(models.Model):
    """Represents a rental property owned by a landlord."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='properties',
    )
    name = models.CharField(max_length=150, verbose_name='Property ka Naam')
    address = models.TextField(verbose_name='Pata (Address)')
    late_fee_per_day = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
        verbose_name='Rozana Late Fee (₹/din, optional)',
    )

    class Meta:
        verbose_name_plural = 'Properties'
        ordering = ['name']

    def __str__(self):
        return self.name


class Tenant(models.Model):
    """Represents a tenant living in a landlord's property."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='tenants',
    )
    property = models.ForeignKey(
        Property,
        on_delete=models.CASCADE,
        related_name='tenants',
        verbose_name='Property',
    )
    name = models.CharField(max_length=150, verbose_name='Tenant ka Naam')
    phone = models.CharField(max_length=20, verbose_name='Phone Number')
    room_no = models.CharField(max_length=50, verbose_name='Room No.')
    monthly_rent = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        verbose_name='Mahine ka Kiraya (₹)',
    )
    rent_due_day = models.PositiveSmallIntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(28)],
        verbose_name='Kiraya Due Tareekh (1-28)',
    )
    move_in_date = models.DateField(verbose_name='Move-in Tareekh')
    agreement_start_date = models.DateField(
        null=True,
        blank=True,
        verbose_name='Agreement Shuru Tareekh',
    )
    agreement_end_date = models.DateField(
        null=True,
        blank=True,
        verbose_name='Agreement Khatam Tareekh',
    )
    security_deposit = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
        verbose_name='Security Deposit (₹)',
    )
    aadhaar_document = models.FileField(
        upload_to='aadhaar_docs/',
        null=True,
        blank=True,
        verbose_name='Aadhaar / ID Document (Optional)',
    )
    move_out_date = models.DateField(
        null=True,
        blank=True,
        verbose_name='Move-out Tareekh',
    )
    deposit_settlement_note = models.TextField(
        blank=True,
        default='',
        verbose_name='Deposit Settlement Note',
    )
    is_active = models.BooleanField(default=True, verbose_name='Active hai?')

    class Meta:
        ordering = ['room_no', 'name']

    @builtins.property
    def agreement_days_left(self):
        if not self.agreement_end_date:
            return None
        return (self.agreement_end_date - timezone.localdate()).days

    def __str__(self):
        return f'{self.name} (Room {self.room_no})'


class RentPayment(models.Model):
    """Tracks a tenant's monthly rent, electricity, late fee, and payment summary."""

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name='payments',
    )
    month = models.DateField(verbose_name='Mahina (1st date)')
    base_rent = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    units_used = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    per_unit_rate = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    electricity_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    amount_due = models.DecimalField(max_digits=10, decimal_places=2)
    late_fee_applied = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    amount_paid = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    paid_on = models.DateField(null=True, blank=True)
    payment_mode = models.CharField(
        max_length=20,
        choices=PAYMENT_MODE_CHOICES,
        default='Cash',
        blank=True,
    )
    receipt_number = models.CharField(
        max_length=30,
        unique=True,
        null=True,
        blank=True,
    )
    note = models.TextField(blank=True, default='')

    class Meta:
        unique_together = ('tenant', 'month')
        ordering = ['-month', 'tenant__room_no', 'tenant__name']

    def save(self, *args, **kwargs):
        if self.month:
            self.month = self.month.replace(day=1)

        if self.units_used > Decimal('0.00') or self.per_unit_rate > Decimal('0.00'):
            self.electricity_amount = (
                self.units_used * self.per_unit_rate
            ).quantize(Decimal('0.01'))

        if (
            not self.pk
            and self.base_rent == Decimal('0.00')
            and self.amount_due > Decimal('0.00')
        ):
            self.base_rent = max(
                Decimal('0.00'),
                self.amount_due - self.electricity_amount - self.late_fee_applied,
            )

        if (
            self.base_rent > Decimal('0.00')
            or self.electricity_amount > Decimal('0.00')
            or self.late_fee_applied > Decimal('0.00')
        ):
            self.amount_due = (
                self.base_rent + self.electricity_amount + self.late_fee_applied
            )

        super().save(*args, **kwargs)

        if not self.receipt_number:
            year = self.month.year if self.month else timezone.localdate().year
            prefix = f'RT-{year}-'
            last_row = (
                RentPayment.objects.filter(receipt_number__startswith=prefix)
                .order_by('-receipt_number')
                .values_list('receipt_number', flat=True)
                .first()
            )
            last_num = 0
            if last_row:
                try:
                    last_num = int(last_row.rsplit('-', 1)[-1])
                except ValueError:
                    last_num = 0
            self.receipt_number = f'{prefix}{last_num + 1:04d}'
            RentPayment.objects.filter(pk=self.pk).update(
                receipt_number=self.receipt_number
            )

    @property
    def due_date(self):
        return self.month.replace(day=self.tenant.rent_due_day)

    @property
    def balance(self):
        return self.amount_due - self.amount_paid

    def recalculate_payments(self):
        """Recompute amount_paid, paid_on, and payment_mode from Payment entries."""
        agg = self.payment_entries.aggregate(total=models.Sum('amount'))
        self.amount_paid = agg['total'] or Decimal('0.00')
        latest = self.payment_entries.order_by('-date', '-id').first()
        if latest:
            self.paid_on = latest.date
            self.payment_mode = latest.mode
        else:
            self.paid_on = None
        self.save(update_fields=['amount_paid', 'paid_on', 'payment_mode'])

    def sync_late_fee(self, today=None):
        """Sync overdue per-day late fee into amount_due without double-counting."""
        if today is None:
            today = timezone.localdate()
        if self.amount_paid >= self.amount_due:
            return False
        rate = self.tenant.property.late_fee_per_day or Decimal('0.00')
        days_late = (today - self.due_date).days
        expected_fee = (
            rate * Decimal(days_late)
            if (days_late > 0 and rate > Decimal('0.00'))
            else Decimal('0.00')
        )
        if expected_fee != self.late_fee_applied:
            self.late_fee_applied = expected_fee
            self.amount_due = (
                self.base_rent + self.electricity_amount + self.late_fee_applied
            )
            self.save(update_fields=['amount_due', 'late_fee_applied'])
            return True
        return False

    def get_status(self, today=None):
        if today is None:
            today = timezone.localdate()
        if self.amount_paid >= self.amount_due:
            return 'Paid'
        if today > self.due_date:
            return 'Overdue'
        if self.amount_paid > Decimal('0.00'):
            return 'Partial'
        return 'Pending'

    @property
    def status(self):
        return self.get_status()

    def get_due_info(self, today=None):
        """Return (label_text, bootstrap_css_class) for the due date column."""
        if today is None:
            today = timezone.localdate()
        if self.get_status(today=today) == 'Paid':
            if self.paid_on:
                return f"Paid on {self.paid_on.strftime('%d %b %Y')}", 'text-success'
            return 'Paid', 'text-success'
        days_diff = (self.due_date - today).days
        if days_diff > 0:
            return f'{days_diff} din baaki', 'text-success'
        if days_diff == 0:
            return 'Aaj dena hai', 'text-warning fw-semibold'
        return f'{abs(days_diff)} din late', 'text-danger fw-semibold'

    @property
    def due_label(self):
        return self.get_due_info()[0]

    @property
    def due_label_class(self):
        return self.get_due_info()[1]

    @property
    def whatsapp_url(self):
        digits = ''.join(ch for ch in (self.tenant.phone or '') if ch.isdigit())
        if len(digits) == 10:
            digits = f'91{digits}'
        due_str = self.due_date.strftime('%d %b %Y')
        month_str = self.month.strftime('%B %Y')
        msg = (
            f'Namaste {self.tenant.name}, {month_str} ka rent '
            f'₹{self.balance} {due_str} ko due tha. Kripya jaldi bhej dein.'
        )
        return f'https://wa.me/{digits}?text={quote(msg)}'

    def __str__(self):
        return f'{self.tenant.name} - {self.month:%b %Y} ({self.status})'


class Payment(models.Model):
    """Individual partial or full payment entry linked to a RentPayment."""

    rent_payment = models.ForeignKey(
        RentPayment,
        on_delete=models.CASCADE,
        related_name='payment_entries',
    )
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    date = models.DateField(default=timezone.localdate)
    mode = models.CharField(
        max_length=20,
        choices=PAYMENT_MODE_CHOICES,
        default='Cash',
    )
    note = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-id']

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self.rent_payment.recalculate_payments()

    def delete(self, *args, **kwargs):
        rent_payment = self.rent_payment
        super().delete(*args, **kwargs)
        rent_payment.recalculate_payments()

    def __str__(self):
        return f'{self.rent_payment.tenant.name} - ₹{self.amount} ({self.mode})'
