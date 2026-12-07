from decimal import Decimal

from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.utils import timezone

from .models import PAYMENT_MODE_CHOICES, Property, Tenant


def _apply_bootstrap_classes(fields):
    """Add Bootstrap 5 classes to form fields consistently."""
    for field in fields.values():
        widget = field.widget
        if isinstance(widget, forms.CheckboxInput):
            widget.attrs.setdefault('class', 'form-check-input')
        elif isinstance(widget, forms.Select):
            widget.attrs.setdefault('class', 'form-select')
        else:
            widget.attrs.setdefault('class', 'form-control')


class HinglishAuthenticationForm(AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = 'Username'
        self.fields['password'].label = 'Password'
        _apply_bootstrap_classes(self.fields)


class SignUpForm(UserCreationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = 'Username'
        self.fields['password1'].label = 'Password'
        self.fields['password2'].label = 'Password Dobara Daalein'
        _apply_bootstrap_classes(self.fields)


class PropertyForm(forms.ModelForm):
    class Meta:
        model = Property
        fields = ['name', 'address', 'late_fee_per_day']
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': 'Jaise: Shanti Niwas'}),
            'address': forms.Textarea(attrs={'rows': 3, 'placeholder': 'Poora pata likhein'}),
            'late_fee_per_day': forms.NumberInput(attrs={'step': '0.01', 'min': '0'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self.fields)

    def clean_late_fee_per_day(self):
        fee = self.cleaned_data.get('late_fee_per_day')
        if fee is None:
            return Decimal('0.00')
        if fee < Decimal('0.00'):
            raise forms.ValidationError('Late fee 0 se kam nahi ho sakti.')
        return fee


class TenantForm(forms.ModelForm):
    class Meta:
        model = Tenant
        fields = [
            'property',
            'name',
            'phone',
            'room_no',
            'monthly_rent',
            'rent_due_day',
            'move_in_date',
            'agreement_start_date',
            'agreement_end_date',
            'security_deposit',
            'aadhaar_document',
            'is_active',
        ]
        widgets = {
            'move_in_date': forms.DateInput(attrs={'type': 'date'}),
            'agreement_start_date': forms.DateInput(attrs={'type': 'date'}),
            'agreement_end_date': forms.DateInput(attrs={'type': 'date'}),
            'monthly_rent': forms.NumberInput(attrs={'step': '0.01', 'min': '1'}),
            'rent_due_day': forms.NumberInput(attrs={'min': '1', 'max': '28'}),
            'security_deposit': forms.NumberInput(attrs={'step': '0.01', 'min': '0'}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields['property'].queryset = Property.objects.filter(owner=user)
        _apply_bootstrap_classes(self.fields)

    def clean_monthly_rent(self):
        rent = self.cleaned_data['monthly_rent']
        if rent <= Decimal('0.00'):
            raise forms.ValidationError('Mahine ka kiraya 0 se zyada hona chahiye.')
        return rent

    def clean_rent_due_day(self):
        day = self.cleaned_data['rent_due_day']
        if day < 1 or day > 28:
            raise forms.ValidationError('Due tareekh 1 se 28 ke beech honi chahiye.')
        return day

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get('agreement_start_date')
        end = cleaned.get('agreement_end_date')
        if start and end and end < start:
            self.add_error(
                'agreement_end_date',
                'Agreement khatam tareekh shuru tareekh se pehle nahi ho sakti.',
            )
        return cleaned


class RentPaymentForm(forms.Form):
    units_used = forms.DecimalField(
        required=False,
        max_digits=8,
        decimal_places=2,
        min_value=Decimal('0.00'),
        label='Bijli Units (Optional)',
        widget=forms.NumberInput(attrs={'step': '0.01', 'min': '0'}),
    )
    per_unit_rate = forms.DecimalField(
        required=False,
        max_digits=8,
        decimal_places=2,
        min_value=Decimal('0.00'),
        label='Per Unit Rate ₹ (Optional)',
        widget=forms.NumberInput(attrs={'step': '0.01', 'min': '0'}),
    )
    mode = forms.ChoiceField(
        required=False,
        choices=PAYMENT_MODE_CHOICES,
        initial='Cash',
        label='Payment Mode',
    )
    date = forms.DateField(
        required=False,
        label='Payment Tareekh',
        widget=forms.DateInput(attrs={'type': 'date'}),
    )
    amount = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal('0.01'),
        label='Kitna Payment Mila (₹)',
        widget=forms.NumberInput(attrs={'step': '0.01', 'min': '0.01'}),
    )
    note = forms.CharField(
        required=False,
        label='Note (Optional)',
        widget=forms.Textarea(
            attrs={'rows': 2, 'placeholder': 'Jaise: UPI ref / Cash mila'}
        ),
    )

    def __init__(self, *args, rent_payment=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.rent_payment = rent_payment
        if rent_payment is not None:
            self.fields['units_used'].initial = rent_payment.units_used
            self.fields['per_unit_rate'].initial = rent_payment.per_unit_rate
            self.fields['mode'].initial = rent_payment.payment_mode or 'Cash'
            self.fields['date'].initial = timezone.localdate()
            self.fields['amount'].initial = rent_payment.balance
        _apply_bootstrap_classes(self.fields)

    def clean_mode(self):
        return self.cleaned_data.get('mode') or 'Cash'

    def clean_date(self):
        return self.cleaned_data.get('date') or timezone.localdate()

    def clean(self):
        cleaned = super().clean()
        if self.rent_payment is None:
            return cleaned

        units = cleaned.get('units_used')
        rate = cleaned.get('per_unit_rate')
        if units is None:
            units = self.rent_payment.units_used
            cleaned['units_used'] = units
        if rate is None:
            rate = self.rent_payment.per_unit_rate
            cleaned['per_unit_rate'] = rate

        elec = (units * rate).quantize(Decimal('0.01'))
        cleaned['computed_electricity'] = elec

        updated_due = (
            self.rent_payment.base_rent
            + elec
            + self.rent_payment.late_fee_applied
        )
        updated_balance = updated_due - self.rent_payment.amount_paid

        amount = cleaned.get('amount')
        if amount is not None and amount > updated_balance:
            self.add_error(
                'amount',
                f'Payment baaki rakam (₹{updated_balance}) se zyada nahi ho sakta.',
            )
        return cleaned


class TenantVacateForm(forms.Form):
    move_out_date = forms.DateField(
        label='Move-out Tareekh',
        widget=forms.DateInput(attrs={'type': 'date'}),
    )
    deposit_settlement_note = forms.CharField(
        required=False,
        label='Deposit Settlement Note',
        widget=forms.Textarea(
            attrs={
                'rows': 3,
                'placeholder': 'Jaise: Security deposit ₹10,000 wapas kiya / ₹1,500 painting kata',
            }
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['move_out_date'].initial = timezone.localdate()
        _apply_bootstrap_classes(self.fields)
