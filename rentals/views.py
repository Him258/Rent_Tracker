from datetime import datetime, timedelta
from decimal import Decimal
import os
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from .forms import (
    PropertyForm,
    RentPaymentForm,
    SignUpForm,
    TenantForm,
    TenantVacateForm,
)
from .models import Payment, Property, RentPayment, Tenant


def _parse_month(month_str):
    """Parse YYYY-MM string into the 1st day of that month, defaulting to current month."""
    if month_str:
        try:
            return datetime.strptime(month_str, '%Y-%m').date().replace(day=1)
        except ValueError:
            pass
    return timezone.localdate().replace(day=1)


def _ensure_month_payments(user, month):
    """Auto-create RentPayment rows for all active tenants of user for the given month."""
    active_tenants = Tenant.objects.filter(
        owner=user,
        is_active=True,
    ).select_related('property')

    for tenant in active_tenants:
        RentPayment.objects.get_or_create(
            tenant=tenant,
            month=month,
            defaults={
                'base_rent': tenant.monthly_rent,
                'amount_due': tenant.monthly_rent,
            },
        )


def signup(request):
    """Register a new landlord account and log them in."""
    if request.user.is_authenticated:
        return redirect('dashboard')

    if request.method == 'POST':
        form = SignUpForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, 'Account ban gaya! Rent Tracker mein aapka swagat hai.')
            return redirect('dashboard')
    else:
        form = SignUpForm()

    return render(request, 'registration/signup.html', {'form': form})


@login_required
def dashboard(request):
    """Show monthly summary cards, weekly due & agreement alerts, and sorted table."""
    today = timezone.localdate()
    selected_month = _parse_month(request.GET.get('month', '').strip())
    status_filter = request.GET.get('status', '').strip()

    _ensure_month_payments(request.user, selected_month)

    all_payments = list(
        RentPayment.objects.filter(
            tenant__owner=request.user,
            month=selected_month,
        ).select_related('tenant', 'tenant__property')
    )
    for payment in all_payments:
        payment.sync_late_fee(today=today)

    all_payments.sort(
        key=lambda p: (
            0 if p.get_status(today=today) == 'Overdue' else 1,
            p.due_date,
            p.tenant.room_no,
            p.tenant.name,
        )
    )

    total_rent = sum((p.amount_due for p in all_payments), Decimal('0.00'))
    total_paid = sum((p.amount_paid for p in all_payments), Decimal('0.00'))
    total_balance = total_rent - total_paid

    overdue_payments = [p for p in all_payments if p.get_status(today=today) == 'Overdue']
    overdue_count = len(overdue_payments)
    overdue_amount = sum((p.balance for p in overdue_payments), Decimal('0.00'))

    if status_filter in {'Paid', 'Partial', 'Pending', 'Overdue'}:
        payments = [p for p in all_payments if p.get_status(today=today) == status_filter]
    else:
        status_filter = ''
        payments = all_payments

    week_end = today + timedelta(days=7)
    due_window_months = {today.replace(day=1), week_end.replace(day=1)}
    for m in due_window_months:
        if m != selected_month:
            _ensure_month_payments(request.user, m)

    due_candidates = RentPayment.objects.filter(
        tenant__owner=request.user,
        tenant__is_active=True,
        month__in=due_window_months,
    ).select_related('tenant', 'tenant__property')

    due_this_week = []
    for payment in due_candidates:
        if today <= payment.due_date <= week_end and payment.get_status(today=today) != 'Paid':
            due_this_week.append(payment)
    due_this_week.sort(key=lambda p: (p.due_date, p.tenant.room_no, p.tenant.name))

    alert_end = today + timedelta(days=30)
    agreement_alerts = list(
        Tenant.objects.filter(
            owner=request.user,
            is_active=True,
            agreement_end_date__isnull=False,
            agreement_end_date__gte=today,
            agreement_end_date__lte=alert_end,
        )
        .select_related('property')
        .order_by('agreement_end_date', 'name')
    )

    context = {
        'selected_month': selected_month,
        'month_value': selected_month.strftime('%Y-%m'),
        'status_filter': status_filter,
        'payments': payments,
        'due_this_week': due_this_week,
        'agreement_alerts': agreement_alerts,
        'total_rent': total_rent,
        'total_paid': total_paid,
        'total_balance': total_balance,
        'overdue_count': overdue_count,
        'overdue_amount': overdue_amount,
        'has_properties': Property.objects.filter(owner=request.user).exists(),
        'has_tenants': Tenant.objects.filter(owner=request.user).exists(),
    }
    return render(request, 'rentals/dashboard.html', context)


@login_required
def take_payment(request, pk):
    """Record a full or partial payment (with optional electricity bill) for a RentPayment."""
    payment = get_object_or_404(
        RentPayment.objects.select_related('tenant', 'tenant__property').prefetch_related(
            'payment_entries'
        ),
        pk=pk,
        tenant__owner=request.user,
    )
    payment.sync_late_fee()

    if payment.balance <= Decimal('0.00'):
        messages.info(request, 'Is mahine ka poora kiraya pehle hi mil chuka hai.')
        return redirect('receipt', pk=payment.pk)

    if request.method == 'POST':
        form = RentPaymentForm(request.POST, rent_payment=payment)
        if form.is_valid():
            units = form.cleaned_data['units_used']
            rate = form.cleaned_data['per_unit_rate']
            elec = form.cleaned_data['computed_electricity']
            amount = form.cleaned_data['amount']
            mode = form.cleaned_data['mode']
            pay_date = form.cleaned_data['date']
            note_text = form.cleaned_data['note'].strip()

            payment.units_used = units
            payment.per_unit_rate = rate
            payment.electricity_amount = elec
            payment.amount_due = (
                payment.base_rent + elec + payment.late_fee_applied
            )
            if note_text:
                payment.note = f'{payment.note}\n{note_text}'.strip()
            payment.save()

            Payment.objects.create(
                rent_payment=payment,
                amount=amount,
                date=pay_date,
                mode=mode,
                note=note_text,
            )

            messages.success(
                request,
                f'{payment.tenant.name} ka ₹{amount} ({mode}) payment darj ho gaya!',
            )
            query = urlencode({'month': payment.month.strftime('%Y-%m')})
            return redirect(f"{reverse('dashboard')}?{query}")
    else:
        form = RentPaymentForm(rent_payment=payment)

    return render(
        request,
        'rentals/take_payment.html',
        {
            'payment': payment,
            'form': form,
            'payment_entries': payment.payment_entries.all(),
        },
    )


@login_required
def receipt(request, pk):
    """Render a printable rent receipt for a specific RentPayment."""
    payment = get_object_or_404(
        RentPayment.objects.select_related(
            'tenant', 'tenant__property', 'tenant__owner'
        ).prefetch_related('payment_entries'),
        pk=pk,
        tenant__owner=request.user,
    )
    payment.sync_late_fee()
    return render(
        request,
        'rentals/receipt.html',
        {
            'payment': payment,
            'payment_entries': payment.payment_entries.all(),
        },
    )


@login_required
def property_add(request):
    """Add a new property and show existing properties owned by the landlord."""
    if request.method == 'POST':
        form = PropertyForm(request.POST)
        if form.is_valid():
            prop = form.save(commit=False)
            prop.owner = request.user
            prop.save()
            messages.success(request, f"Property '{prop.name}' add ho gayi!")
            return redirect('property_add')
    else:
        form = PropertyForm()

    properties = Property.objects.filter(owner=request.user)
    return render(
        request,
        'rentals/property_form.html',
        {'form': form, 'properties': properties},
    )


@login_required
def tenant_list(request):
    """List tenants with search (name/room/phone), property filter, and pagination."""
    q = request.GET.get('q', '').strip()
    property_id = request.GET.get('property', '').strip()

    tenants_qs = Tenant.objects.filter(owner=request.user).select_related('property')
    if q:
        tenants_qs = tenants_qs.filter(
            Q(name__icontains=q) | Q(room_no__icontains=q) | Q(phone__icontains=q)
        )
    if property_id:
        tenants_qs = tenants_qs.filter(property_id=property_id)

    paginator = Paginator(tenants_qs, 10)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(
        request,
        'rentals/tenant_list.html',
        {
            'tenants': page_obj.object_list,
            'page_obj': page_obj,
            'properties': Property.objects.filter(owner=request.user),
            'q': q,
            'selected_property': property_id,
        },
    )


@login_required
def tenant_detail(request, pk):
    """Show a tenant's full profile, agreement/deposit info, and monthly payment history."""
    tenant = get_object_or_404(
        Tenant.objects.select_related('property'),
        pk=pk,
        owner=request.user,
    )
    today = timezone.localdate()
    payments = list(
        tenant.payments.prefetch_related('payment_entries').order_by('-month')
    )
    for payment in payments:
        payment.sync_late_fee(today=today)

    total_due = sum((p.amount_due for p in payments), Decimal('0.00'))
    total_paid = sum((p.amount_paid for p in payments), Decimal('0.00'))
    total_balance = total_due - total_paid

    return render(
        request,
        'rentals/tenant_detail.html',
        {
            'tenant': tenant,
            'payments': payments,
            'total_due': total_due,
            'total_paid': total_paid,
            'total_balance': total_balance,
        },
    )


@login_required
def tenant_add(request):
    """Add a new tenant under one of the landlord's properties."""
    if request.method == 'POST':
        form = TenantForm(request.POST, request.FILES, user=request.user)
        if form.is_valid():
            tenant = form.save(commit=False)
            tenant.owner = request.user
            tenant.save()
            messages.success(request, f"Naya tenant '{tenant.name}' joda gaya!")
            return redirect('tenant_detail', pk=tenant.pk)
    else:
        form = TenantForm(user=request.user)

    has_properties = Property.objects.filter(owner=request.user).exists()
    return render(
        request,
        'rentals/tenant_form.html',
        {'form': form, 'is_edit': False, 'has_properties': has_properties},
    )


@login_required
def tenant_edit(request, pk):
    """Edit an existing tenant owned by the logged-in landlord."""
    tenant = get_object_or_404(Tenant, pk=pk, owner=request.user)

    if request.method == 'POST':
        form = TenantForm(
            request.POST, request.FILES, instance=tenant, user=request.user
        )
        if form.is_valid():
            form.save()
            messages.success(request, f"Tenant '{tenant.name}' update ho gaya!")
            return redirect('tenant_detail', pk=tenant.pk)
    else:
        form = TenantForm(instance=tenant, user=request.user)

    return render(
        request,
        'rentals/tenant_form.html',
        {'form': form, 'tenant': tenant, 'is_edit': True, 'has_properties': True},
    )


@login_required
def tenant_vacate(request, pk):
    """Mark an active tenant as vacated with move_out_date and deposit settlement note."""
    tenant = get_object_or_404(
        Tenant.objects.select_related('property'),
        pk=pk,
        owner=request.user,
    )

    if not tenant.is_active:
        messages.info(request, f"Tenant '{tenant.name}' pehle hi room khali kar chuke hain.")
        return redirect('tenant_detail', pk=tenant.pk)

    if request.method == 'POST':
        form = TenantVacateForm(request.POST)
        if form.is_valid():
            tenant.is_active = False
            tenant.move_out_date = form.cleaned_data['move_out_date']
            tenant.deposit_settlement_note = form.cleaned_data[
                'deposit_settlement_note'
            ].strip()
            tenant.save()
            messages.success(
                request,
                f"Tenant '{tenant.name}' ka room khali mark ho gaya. Purani history safe hai.",
            )
            return redirect('tenant_detail', pk=tenant.pk)
    else:
        form = TenantVacateForm()

    return render(
        request,
        'rentals/tenant_vacate.html',
        {'tenant': tenant, 'form': form},
    )


@login_required
def tenant_aadhaar(request, pk):
    """Serve a tenant's Aadhaar document only to the owning landlord."""
    tenant = get_object_or_404(Tenant, pk=pk, owner=request.user)
    if not tenant.aadhaar_document:
        raise Http404('Aadhaar document upload nahi hua hai.')
    filename = os.path.basename(tenant.aadhaar_document.name)
    return FileResponse(
        tenant.aadhaar_document.open('rb'),
        as_attachment=False,
        filename=filename,
    )


@login_required
def tenant_delete(request, pk):
    """Confirm and delete a tenant owned by the logged-in landlord."""
    tenant = get_object_or_404(Tenant, pk=pk, owner=request.user)

    if request.method == 'POST':
        name = tenant.name
        tenant.delete()
        messages.success(request, f"Tenant '{name}' delete ho gaya.")
        return redirect('tenant_list')

    return render(request, 'rentals/tenant_confirm_delete.html', {'tenant': tenant})
