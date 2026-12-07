from django.contrib import admin

from .models import Payment, Property, RentPayment, Tenant


@admin.register(Property)
class PropertyAdmin(admin.ModelAdmin):
    list_display = ('name', 'owner', 'late_fee_per_day', 'address')
    list_filter = ('owner',)
    search_fields = ('name', 'address', 'owner__username')


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = (
        'name',
        'room_no',
        'property',
        'owner',
        'monthly_rent',
        'rent_due_day',
        'security_deposit',
        'agreement_end_date',
        'is_active',
    )
    list_filter = ('is_active', 'property', 'owner')
    search_fields = ('name', 'phone', 'room_no', 'property__name')


@admin.register(RentPayment)
class RentPaymentAdmin(admin.ModelAdmin):
    list_display = (
        'receipt_number',
        'tenant',
        'month',
        'due_date',
        'base_rent',
        'electricity_amount',
        'late_fee_applied',
        'amount_due',
        'amount_paid',
        'balance',
        'payment_mode',
        'status',
    )
    list_filter = ('month', 'payment_mode', 'tenant__property', 'tenant__owner')
    search_fields = ('receipt_number', 'tenant__name', 'tenant__room_no', 'note')


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ('rent_payment', 'amount', 'date', 'mode', 'note')
    list_filter = ('mode', 'date')
    search_fields = ('rent_payment__tenant__name', 'rent_payment__receipt_number', 'note')
