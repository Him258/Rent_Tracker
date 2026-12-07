from datetime import date
from decimal import Decimal
import tempfile
from unittest.mock import patch
from urllib.parse import unquote

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Payment, Property, RentPayment, Tenant


class RentTrackerTests(TestCase):
    def setUp(self):
        self.landlord1 = User.objects.create_user(
            username='landlord1',
            password='password123',
        )
        self.landlord2 = User.objects.create_user(
            username='landlord2',
            password='password123',
        )

        self.prop1 = Property.objects.create(
            owner=self.landlord1,
            name='Shanti Niwas',
            address='MG Road, Pune',
        )
        self.prop2 = Property.objects.create(
            owner=self.landlord2,
            name='Ganga Residency',
            address='Civil Lines, Jaipur',
        )

        self.tenant1 = Tenant.objects.create(
            owner=self.landlord1,
            property=self.prop1,
            name='Ramesh Kumar',
            phone='9876543210',
            room_no='101',
            monthly_rent=Decimal('10000.00'),
            rent_due_day=5,
            move_in_date=date(2026, 1, 1),
            security_deposit=Decimal('20000.00'),
            is_active=True,
        )
        self.tenant2 = Tenant.objects.create(
            owner=self.landlord2,
            property=self.prop2,
            name='Suresh Verma',
            phone='9123456789',
            room_no='202',
            monthly_rent=Decimal('15000.00'),
            rent_due_day=5,
            move_in_date=date(2026, 2, 1),
            is_active=True,
        )

    def test_dashboard_redirects_when_not_logged_in(self):
        response = self.client.get(reverse('dashboard'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('login'), response.url)

    @patch('django.utils.timezone.localdate', return_value=date(2026, 12, 2))
    def test_payment_flow_pending_to_partial_to_paid(self, _mock_today):
        self.client.force_login(self.landlord1)

        dash_url = f"{reverse('dashboard')}?month=2026-12"
        response = self.client.get(dash_url)
        self.assertEqual(response.status_code, 200)

        payment = RentPayment.objects.get(tenant=self.tenant1, month=date(2026, 12, 1))
        self.assertEqual(payment.status, 'Pending')
        self.assertEqual(payment.balance, Decimal('10000.00'))
        self.assertRegex(payment.receipt_number, r'^RT-2026-\d{4}$')

        # Partial payment of 4000
        pay_url = reverse('take_payment', args=[payment.pk])
        response = self.client.post(
            pay_url,
            {'amount': '4000.00', 'mode': 'UPI', 'note': 'Pehla hissa UPI se'},
        )
        self.assertEqual(response.status_code, 302)
        payment.refresh_from_db()
        self.assertEqual(payment.amount_paid, Decimal('4000.00'))
        self.assertEqual(payment.balance, Decimal('6000.00'))
        self.assertEqual(payment.status, 'Partial')
        self.assertEqual(payment.payment_mode, 'UPI')
        self.assertIsNotNone(payment.paid_on)

        # Remaining payment of 6000
        response = self.client.post(
            pay_url,
            {'amount': '6000.00', 'mode': 'Cash', 'note': 'Baaki cash mila'},
        )
        self.assertEqual(response.status_code, 302)
        payment.refresh_from_db()
        self.assertEqual(payment.amount_paid, Decimal('10000.00'))
        self.assertEqual(payment.balance, Decimal('0.00'))
        self.assertEqual(payment.status, 'Paid')
        self.assertEqual(payment.payment_entries.count(), 2)

    def test_landlord_cannot_access_other_landlord_data_returns_404(self):
        payment2 = RentPayment.objects.create(
            tenant=self.tenant2,
            month=date(2026, 12, 1),
            amount_due=self.tenant2.monthly_rent,
        )

        self.client.force_login(self.landlord1)

        dash_response = self.client.get(f"{reverse('dashboard')}?month=2026-12")
        self.assertContains(dash_response, self.tenant1.name)
        self.assertNotContains(dash_response, self.tenant2.name)

        self.assertEqual(
            self.client.get(reverse('tenant_detail', args=[self.tenant2.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse('tenant_edit', args=[self.tenant2.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse('tenant_vacate', args=[self.tenant2.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse('tenant_delete', args=[self.tenant2.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse('take_payment', args=[payment2.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse('receipt', args=[payment2.pk])).status_code,
            404,
        )

    def test_due_date_calculation(self):
        payment_dec = RentPayment.objects.create(
            tenant=self.tenant1,
            month=date(2026, 12, 15),
            amount_due=self.tenant1.monthly_rent,
        )
        self.assertEqual(payment_dec.due_date, date(2026, 12, 5))

        feb_tenant = Tenant.objects.create(
            owner=self.landlord1,
            property=self.prop1,
            name='Anita Sharma',
            phone='9000000001',
            room_no='102',
            monthly_rent=Decimal('8000.00'),
            rent_due_day=28,
            move_in_date=date(2026, 1, 1),
        )
        payment_feb = RentPayment.objects.create(
            tenant=feb_tenant,
            month=date(2026, 2, 1),
            amount_due=feb_tenant.monthly_rent,
        )
        self.assertEqual(payment_feb.due_date, date(2026, 2, 28))

    def test_overdue_status_and_due_labels(self):
        today = date(2026, 12, 10)

        overdue_payment = RentPayment.objects.create(
            tenant=self.tenant1,
            month=date(2026, 12, 1),
            amount_due=Decimal('10000.00'),
            amount_paid=Decimal('4000.00'),
        )
        self.assertEqual(overdue_payment.get_status(today=today), 'Overdue')
        label, css = overdue_payment.get_due_info(today=today)
        self.assertEqual(label, '5 din late')
        self.assertIn('text-danger', css)

        due_today_tenant = Tenant.objects.create(
            owner=self.landlord1,
            property=self.prop1,
            name='Vikram',
            phone='9000000002',
            room_no='103',
            monthly_rent=Decimal('9000.00'),
            rent_due_day=10,
            move_in_date=date(2026, 1, 1),
        )
        due_today_payment = RentPayment.objects.create(
            tenant=due_today_tenant,
            month=date(2026, 12, 1),
            amount_due=Decimal('9000.00'),
        )
        self.assertEqual(due_today_payment.get_status(today=today), 'Pending')
        label, css = due_today_payment.get_due_info(today=today)
        self.assertEqual(label, 'Aaj dena hai')
        self.assertIn('text-warning', css)

        future_tenant = Tenant.objects.create(
            owner=self.landlord1,
            property=self.prop1,
            name='Pooja',
            phone='9000000003',
            room_no='104',
            monthly_rent=Decimal('7000.00'),
            rent_due_day=13,
            move_in_date=date(2026, 1, 1),
        )
        future_payment = RentPayment.objects.create(
            tenant=future_tenant,
            month=date(2026, 12, 1),
            amount_due=Decimal('7000.00'),
        )
        self.assertEqual(future_payment.get_status(today=today), 'Pending')
        label, css = future_payment.get_due_info(today=today)
        self.assertEqual(label, '3 din baaki')
        self.assertIn('text-success', css)

        overdue_payment.amount_paid = Decimal('10000.00')
        overdue_payment.paid_on = today
        overdue_payment.save()
        self.assertEqual(overdue_payment.get_status(today=today), 'Paid')
        label, _ = overdue_payment.get_due_info(today=today)
        self.assertEqual(label, 'Paid on 10 Dec 2026')

    @patch('django.utils.timezone.localdate', return_value=date(2026, 12, 10))
    def test_dashboard_sorting_overdue_first_weekly_due_and_summary(self, _mock_today):
        tenant_older_overdue = Tenant.objects.create(
            owner=self.landlord1,
            property=self.prop1,
            name='Older Overdue',
            phone='9000000010',
            room_no='102',
            monthly_rent=Decimal('5000.00'),
            rent_due_day=3,
            move_in_date=date(2026, 1, 1),
        )
        tenant_this_week = Tenant.objects.create(
            owner=self.landlord1,
            property=self.prop1,
            name='Weekly Tenant',
            phone='9000000011',
            room_no='103',
            monthly_rent=Decimal('6000.00'),
            rent_due_day=12,
            move_in_date=date(2026, 1, 1),
        )
        tenant_later = Tenant.objects.create(
            owner=self.landlord1,
            property=self.prop1,
            name='Later Tenant',
            phone='9000000012',
            room_no='104',
            monthly_rent=Decimal('7000.00'),
            rent_due_day=20,
            move_in_date=date(2026, 1, 1),
        )

        self.client.force_login(self.landlord1)
        response = self.client.get(f"{reverse('dashboard')}?month=2026-12")
        self.assertEqual(response.status_code, 200)

        ordered_names = [p.tenant.name for p in response.context['payments']]
        self.assertEqual(
            ordered_names,
            [
                tenant_older_overdue.name,
                self.tenant1.name,
                tenant_this_week.name,
                tenant_later.name,
            ],
        )

        weekly_names = [p.tenant.name for p in response.context['due_this_week']]
        self.assertEqual(weekly_names, [tenant_this_week.name])

        self.assertEqual(response.context['overdue_count'], 2)
        self.assertEqual(response.context['overdue_amount'], Decimal('15000.00'))
        self.assertContains(response, 'Overdue (2)')
        self.assertContains(response, 'Is Hafte Due')

    @patch('django.utils.timezone.localdate', return_value=date(2026, 12, 8))
    def test_optional_per_day_late_fee_auto_added_without_double_counting(self, _mock_today):
        self.prop1.late_fee_per_day = Decimal('100.00')
        self.prop1.save()

        self.client.force_login(self.landlord1)
        dash_url = f"{reverse('dashboard')}?month=2026-12"

        self.client.get(dash_url)
        payment = RentPayment.objects.get(tenant=self.tenant1, month=date(2026, 12, 1))
        self.assertEqual(payment.late_fee_applied, Decimal('300.00'))
        self.assertEqual(payment.amount_due, Decimal('10300.00'))
        self.assertEqual(payment.balance, Decimal('10300.00'))

        self.client.get(dash_url)
        payment.refresh_from_db()
        self.assertEqual(payment.late_fee_applied, Decimal('300.00'))
        self.assertEqual(payment.amount_due, Decimal('10300.00'))

    def test_tenant_agreement_fields_and_aadhaar_upload_protection(self):
        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                self.client.force_login(self.landlord1)
                uploaded = SimpleUploadedFile(
                    'aadhaar.txt',
                    b'sample-aadhaar-content',
                    content_type='text/plain',
                )
                response = self.client.post(
                    reverse('tenant_add'),
                    {
                        'property': self.prop1.pk,
                        'name': 'Kiran Rao',
                        'phone': '9811122233',
                        'room_no': '105',
                        'monthly_rent': '12000.00',
                        'rent_due_day': '7',
                        'move_in_date': '2026-12-01',
                        'agreement_start_date': '2026-12-01',
                        'agreement_end_date': '2027-11-30',
                        'security_deposit': '24000.00',
                        'aadhaar_document': uploaded,
                        'is_active': 'on',
                    },
                )
                self.assertEqual(response.status_code, 302)

                new_tenant = Tenant.objects.get(name='Kiran Rao')
                self.assertEqual(new_tenant.agreement_start_date, date(2026, 12, 1))
                self.assertEqual(new_tenant.agreement_end_date, date(2027, 11, 30))
                self.assertEqual(new_tenant.security_deposit, Decimal('24000.00'))
                self.assertTrue(bool(new_tenant.aadhaar_document))

                # Owner can download Aadhaar
                aadhaar_url = reverse('tenant_aadhaar', args=[new_tenant.pk])
                ok_resp = self.client.get(aadhaar_url)
                self.assertEqual(ok_resp.status_code, 200)
                ok_resp.close()

                # Other landlord gets 404
                self.client.force_login(self.landlord2)
                self.assertEqual(self.client.get(aadhaar_url).status_code, 404)

    @patch('django.utils.timezone.localdate', return_value=date(2026, 12, 10))
    def test_dashboard_agreement_alerts_within_30_days(self, _mock_today):
        expiring_soon = Tenant.objects.create(
            owner=self.landlord1,
            property=self.prop1,
            name='Expiring Soon',
            phone='9000000021',
            room_no='106',
            monthly_rent=Decimal('8000.00'),
            move_in_date=date(2025, 12, 26),
            agreement_start_date=date(2025, 12, 26),
            agreement_end_date=date(2026, 12, 25),
            is_active=True,
        )
        far_future = Tenant.objects.create(
            owner=self.landlord1,
            property=self.prop1,
            name='Far Future',
            phone='9000000022',
            room_no='107',
            monthly_rent=Decimal('8000.00'),
            move_in_date=date(2026, 2, 1),
            agreement_start_date=date(2026, 2, 1),
            agreement_end_date=date(2027, 2, 1),
            is_active=True,
        )

        self.client.force_login(self.landlord1)
        response = self.client.get(reverse('dashboard'))
        self.assertEqual(response.status_code, 200)

        alerts = [t.name for t in response.context['agreement_alerts']]
        self.assertIn(expiring_soon.name, alerts)
        self.assertNotIn(far_future.name, alerts)
        self.assertContains(response, 'Agreement Alerts')

    @patch('django.utils.timezone.localdate', return_value=date(2026, 12, 2))
    def test_electricity_bill_and_multiple_payment_entries_sum(self, _mock_today):
        self.client.force_login(self.landlord1)
        rp = RentPayment.objects.create(
            tenant=self.tenant1,
            month=date(2026, 12, 1),
            base_rent=self.tenant1.monthly_rent,
            amount_due=self.tenant1.monthly_rent,
        )
        pay_url = reverse('take_payment', args=[rp.pk])

        # First partial payment + electricity: 50 units * ₹8 = ₹400 -> total due 10400
        resp1 = self.client.post(
            pay_url,
            {
                'units_used': '50',
                'per_unit_rate': '8',
                'mode': 'UPI',
                'date': '2026-12-02',
                'amount': '3400.00',
                'note': 'First installment + bijli',
            },
        )
        self.assertEqual(resp1.status_code, 302)
        rp.refresh_from_db()
        self.assertEqual(rp.electricity_amount, Decimal('400.00'))
        self.assertEqual(rp.amount_due, Decimal('10400.00'))
        self.assertEqual(rp.amount_paid, Decimal('3400.00'))
        self.assertEqual(rp.balance, Decimal('7000.00'))
        self.assertEqual(rp.status, 'Partial')

        # Second partial payment via Bank Transfer
        resp2 = self.client.post(
            pay_url,
            {
                'units_used': '50',
                'per_unit_rate': '8',
                'mode': 'Bank Transfer',
                'date': '2026-12-03',
                'amount': '7000.00',
                'note': 'Final settlement',
            },
        )
        self.assertEqual(resp2.status_code, 302)
        rp.refresh_from_db()
        self.assertEqual(rp.amount_paid, Decimal('10400.00'))
        self.assertEqual(rp.balance, Decimal('0.00'))
        self.assertEqual(rp.status, 'Paid')
        self.assertEqual(rp.payment_mode, 'Bank Transfer')

        entries = list(Payment.objects.filter(rent_payment=rp))
        self.assertEqual(len(entries), 2)
        self.assertEqual(sum(e.amount for e in entries), rp.amount_paid)

        receipt_resp = self.client.get(reverse('receipt', args=[rp.pk]))
        self.assertContains(receipt_resp, rp.receipt_number)
        self.assertContains(receipt_resp, 'First installment + bijli')
        self.assertContains(receipt_resp, 'Bank Transfer')

    @patch('django.utils.timezone.localdate', return_value=date(2026, 12, 10))
    def test_whatsapp_reminder_url_and_tenant_detail(self, _mock_today):
        rp = RentPayment.objects.create(
            tenant=self.tenant1,
            month=date(2026, 12, 1),
            base_rent=Decimal('10000.00'),
            amount_due=Decimal('10000.00'),
        )
        expected_msg = (
            'Namaste Ramesh Kumar, December 2026 ka rent ₹10000.00 '
            '05 Dec 2026 ko due tha. Kripya jaldi bhej dein.'
        )
        self.assertTrue(rp.whatsapp_url.startswith('https://wa.me/919876543210?text='))
        self.assertEqual(unquote(rp.whatsapp_url.split('text=', 1)[1]), expected_msg)

        self.client.force_login(self.landlord1)
        dash_resp = self.client.get(f"{reverse('dashboard')}?month=2026-12")
        self.assertContains(dash_resp, 'Reminder bhejo')

        detail_resp = self.client.get(reverse('tenant_detail', args=[self.tenant1.pk]))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertEqual(detail_resp.context['total_due'], Decimal('10000.00'))
        self.assertEqual(detail_resp.context['total_paid'], Decimal('0.00'))
        self.assertEqual(detail_resp.context['total_balance'], Decimal('10000.00'))
        self.assertContains(detail_resp, '20000.00')

    def test_tenant_list_search_property_filter_and_pagination(self):
        prop_b = Property.objects.create(
            owner=self.landlord1,
            name='Laxmi Villa',
            address='FC Road, Pune',
        )
        for idx in range(1, 12):
            Tenant.objects.create(
                owner=self.landlord1,
                property=prop_b if idx == 11 else self.prop1,
                name=f'Tenant {idx:02d}',
                phone=f'98000000{idx:02d}',
                room_no=f'R{idx:02d}',
                monthly_rent=Decimal('5000.00'),
                move_in_date=date(2026, 1, 1),
            )

        self.client.force_login(self.landlord1)
        # 12 tenants total for landlord1 -> page 1 has 10, page 2 has 2
        p1 = self.client.get(reverse('tenant_list'))
        self.assertEqual(len(p1.context['tenants']), 10)
        p2 = self.client.get(f"{reverse('tenant_list')}?page=2")
        self.assertEqual(len(p2.context['tenants']), 2)

        # Search by room_no
        search_resp = self.client.get(f"{reverse('tenant_list')}?q=R11")
        self.assertEqual(len(search_resp.context['tenants']), 1)
        self.assertContains(search_resp, 'Tenant 11')

        # Filter by property
        prop_resp = self.client.get(f"{reverse('tenant_list')}?property={prop_b.pk}")
        self.assertEqual(len(prop_resp.context['tenants']), 1)
        self.assertContains(prop_resp, 'Tenant 11')

    def test_tenant_vacate_preserves_history(self):
        rp = RentPayment.objects.create(
            tenant=self.tenant1,
            month=date(2026, 11, 1),
            base_rent=Decimal('10000.00'),
            amount_due=Decimal('10000.00'),
        )
        Payment.objects.create(
            rent_payment=rp,
            amount=Decimal('10000.00'),
            date=date(2026, 11, 4),
            mode='UPI',
            note='Nov paid',
        )

        self.client.force_login(self.landlord1)
        vacate_resp = self.client.post(
            reverse('tenant_vacate', args=[self.tenant1.pk]),
            {
                'move_out_date': '2026-12-06',
                'deposit_settlement_note': 'Deposit ₹20,000 wapas kiya',
            },
        )
        self.assertEqual(vacate_resp.status_code, 302)

        self.tenant1.refresh_from_db()
        self.assertFalse(self.tenant1.is_active)
        self.assertEqual(self.tenant1.move_out_date, date(2026, 12, 6))
        self.assertEqual(
            self.tenant1.deposit_settlement_note,
            'Deposit ₹20,000 wapas kiya',
        )
        # History preserved
        self.assertTrue(RentPayment.objects.filter(pk=rp.pk).exists())
        self.assertEqual(Payment.objects.filter(rent_payment=rp).count(), 1)
