from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from base.models import Expense
from base.monthly_summary import get_monthly_balance_summary


class MonthlyCarryForwardTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="balance_user", password="password123")
        self.other_user = User.objects.create_user(username="other_user", password="password123")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create_tx(self, *, amount, tx_date, transaction_type="DEBIT", user=None, category="Other"):
        return Expense.objects.create(
            user=user or self.user,
            amount=Decimal(str(amount)),
            category=category,
            description="Test transaction",
            date=tx_date,
            paymentType="Bank",
            transaction_type=transaction_type,
        )

    def test_positive_surplus_carries_forward_to_next_month(self):
        # Month 1 (Jan 2026): 5000.00 CREDIT, 3000.00 DEBIT -> 2000.00 closing
        self._create_tx(amount="5000.00", tx_date=date(2026, 1, 5), transaction_type="CREDIT", category="Salary")
        self._create_tx(amount="3000.00", tx_date=date(2026, 1, 20), transaction_type="DEBIT", category="Rent")

        # Month 2 (Feb 2026): 1200.00 CREDIT, 500.00 DEBIT -> 2000.00 opening, 2700.00 closing
        self._create_tx(amount="1200.00", tx_date=date(2026, 2, 1), transaction_type="CREDIT", category="Freelance")
        self._create_tx(amount="500.00", tx_date=date(2026, 2, 14), transaction_type="DEBIT", category="Food")

        # Other user's data must not affect self.user
        self._create_tx(
            amount="9999.00",
            tx_date=date(2026, 1, 10),
            transaction_type="CREDIT",
            user=self.other_user,
        )

        with self.assertNumQueries(1):
            feb_summary = get_monthly_balance_summary(self.user, year=2026, month=2)

        self.assertEqual(feb_summary["opening_balance"], Decimal("2000.00"))
        self.assertEqual(feb_summary["monthly_credit"], Decimal("1200.00"))
        self.assertEqual(feb_summary["monthly_debit"], Decimal("500.00"))
        self.assertEqual(feb_summary["monthly_net"], Decimal("700.00"))
        self.assertEqual(feb_summary["closing_balance"], Decimal("2700.00"))

        response = self.client.get("/api/transactions/monthly-summary?year=2026&month=2")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data,
            {
                "year": 2026,
                "month": 2,
                "opening_balance": "2000.00",
                "monthly_credit": "1200.00",
                "monthly_debit": "500.00",
                "monthly_net": "700.00",
                "closing_balance": "2700.00",
            },
        )

    def test_negative_balance_carry_forward(self):
        # Month 1 (Mar 2026): 1000.00 CREDIT, 2500.00 DEBIT -> -1500.00 closing
        self._create_tx(amount="1000.00", tx_date=date(2026, 3, 2), transaction_type="CREDIT")
        self._create_tx(amount="2500.00", tx_date=date(2026, 3, 15), transaction_type="DEBIT")

        # Month 2 (Apr 2026): 2000.00 CREDIT, 300.00 DEBIT -> -1500.00 opening, 200.00 closing
        self._create_tx(amount="2000.00", tx_date=date(2026, 4, 1), transaction_type="CREDIT")
        self._create_tx(amount="300.00", tx_date=date(2026, 4, 10), transaction_type="DEBIT")

        apr_summary = get_monthly_balance_summary(self.user, year=2026, month=4)
        self.assertEqual(apr_summary["opening_balance"], Decimal("-1500.00"))
        self.assertEqual(apr_summary["monthly_credit"], Decimal("2000.00"))
        self.assertEqual(apr_summary["monthly_debit"], Decimal("300.00"))
        self.assertEqual(apr_summary["monthly_net"], Decimal("1700.00"))
        self.assertEqual(apr_summary["closing_balance"], Decimal("200.00"))

    def test_year_rollover_december_to_january(self):
        # December 2025 boundary transactions
        self._create_tx(amount="4000.00", tx_date=date(2025, 12, 1), transaction_type="CREDIT")
        self._create_tx(amount="1250.25", tx_date=date(2025, 12, 31), transaction_type="DEBIT")

        # January 2026 boundary transactions
        self._create_tx(amount="500.75", tx_date=date(2026, 1, 1), transaction_type="CREDIT")
        self._create_tx(amount="200.50", tx_date=date(2026, 1, 15), transaction_type="DEBIT")

        dec_summary = get_monthly_balance_summary(self.user, year=2025, month=12)
        self.assertEqual(dec_summary["opening_balance"], Decimal("0.00"))
        self.assertEqual(dec_summary["monthly_credit"], Decimal("4000.00"))
        self.assertEqual(dec_summary["monthly_debit"], Decimal("1250.25"))
        self.assertEqual(dec_summary["monthly_net"], Decimal("2749.75"))
        self.assertEqual(dec_summary["closing_balance"], Decimal("2749.75"))

        jan_summary = get_monthly_balance_summary(self.user, year=2026, month=1)
        self.assertEqual(jan_summary["opening_balance"], Decimal("2749.75"))
        self.assertEqual(jan_summary["monthly_credit"], Decimal("500.75"))
        self.assertEqual(jan_summary["monthly_debit"], Decimal("200.50"))
        self.assertEqual(jan_summary["monthly_net"], Decimal("300.25"))
        self.assertEqual(jan_summary["closing_balance"], Decimal("3050.00"))

    def test_backdated_edit_and_deletion_update_subsequent_months(self):
        # Initial transactions in May and June 2026
        tx_may_credit = self._create_tx(amount="5000.00", tx_date=date(2026, 5, 10), transaction_type="CREDIT")
        tx_may_debit = self._create_tx(amount="1000.00", tx_date=date(2026, 5, 20), transaction_type="DEBIT")
        self._create_tx(amount="500.00", tx_date=date(2026, 6, 5), transaction_type="DEBIT")

        june_before = get_monthly_balance_summary(self.user, year=2026, month=6)
        self.assertEqual(june_before["opening_balance"], Decimal("4000.00"))
        self.assertEqual(june_before["closing_balance"], Decimal("3500.00"))

        # Backdate edit: update May credit from 5000 -> 6500
        tx_may_credit.amount = Decimal("6500.00")
        tx_may_credit.save()

        june_after_edit = get_monthly_balance_summary(self.user, year=2026, month=6)
        self.assertEqual(june_after_edit["opening_balance"], Decimal("5500.00"))
        self.assertEqual(june_after_edit["closing_balance"], Decimal("5000.00"))

        # Backdate deletion: delete May debit of 1000
        tx_may_debit.delete()

        june_after_delete = get_monthly_balance_summary(self.user, year=2026, month=6)
        self.assertEqual(june_after_delete["opening_balance"], Decimal("6500.00"))
        self.assertEqual(june_after_delete["closing_balance"], Decimal("6000.00"))

        # Verify no synthetic carry-forward rows were created
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 2)

    def test_decimal_precision_no_float_rounding(self):
        self._create_tx(amount="0.10", tx_date=date(2026, 7, 1), transaction_type="CREDIT")
        self._create_tx(amount="0.20", tx_date=date(2026, 7, 2), transaction_type="CREDIT")

        summary = get_monthly_balance_summary(self.user, year=2026, month=8)
        self.assertEqual(summary["opening_balance"], Decimal("0.30"))
        self.assertIsInstance(summary["opening_balance"], Decimal)

    def test_endpoint_defaults_to_current_local_month_and_validates_params(self):
        self._create_tx(amount="100.00", tx_date=date(2026, 11, 15), transaction_type="CREDIT")
        self._create_tx(amount="40.00", tx_date=date(2026, 12, 1), transaction_type="DEBIT")

        with patch("base.views.localdate", return_value=date(2026, 12, 1)):
            response = self.client.get("/api/transactions/monthly-summary/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["year"], 2026)
        self.assertEqual(response.data["month"], 12)
        self.assertEqual(response.data["opening_balance"], "100.00")
        self.assertEqual(response.data["monthly_debit"], "40.00")
        self.assertEqual(response.data["closing_balance"], "60.00")

        # Invalid month validation
        bad_low = self.client.get("/api/transactions/monthly-summary?year=2026&month=0")
        self.assertEqual(bad_low.status_code, status.HTTP_400_BAD_REQUEST)

        bad_high = self.client.get("/api/transactions/monthly-summary?year=2026&month=13")
        self.assertEqual(bad_high.status_code, status.HTTP_400_BAD_REQUEST)

        bad_str = self.client.get("/api/transactions/monthly-summary?year=abc&month=5")
        self.assertEqual(bad_str.status_code, status.HTTP_400_BAD_REQUEST)

        # Unauthenticated request
        self.client.force_authenticate(user=None)
        unauth = self.client.get("/api/transactions/monthly-summary")
        self.assertEqual(unauth.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_end_to_end_api_flow_with_jwt_auth(self):
        api_client = APIClient()
        token = str(RefreshToken.for_user(self.user).access_token)

        # Authenticate using CookieJWTAuthentication for addExpense / deleteExpense
        api_client.cookies["access_token"] = token
        res_credit = api_client.post(
            "/api/add/expense/",
            {
                "amount": "5000.00",
                "category": "Salary",
                "description": "Month 1 Salary",
                "paymentType": "Bank",
                "transaction_type": "CREDIT",
                "date": "2026-01-05",
            },
            format="json",
        )
        self.assertEqual(res_credit.status_code, status.HTTP_201_CREATED)

        res_debit = api_client.post(
            "/api/add/expense/",
            {
                "amount": "3000.00",
                "category": "Rent",
                "description": "Month 1 Rent",
                "paymentType": "Bank",
                "transaction_type": "DEBIT",
                "date": "2026-01-10",
            },
            format="json",
        )
        self.assertEqual(res_debit.status_code, status.HTTP_201_CREATED)
        debit_id = res_debit.data["data"]["id"]

        # Authenticate using Bearer JWTAuthentication for monthly-summary
        bearer_client = APIClient()
        bearer_client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        feb_res = bearer_client.get("/api/transactions/monthly-summary?year=2026&month=2")
        self.assertEqual(feb_res.status_code, status.HTTP_200_OK)
        self.assertEqual(feb_res.data["opening_balance"], "2000.00")
        self.assertEqual(feb_res.data["closing_balance"], "2000.00")

        # Delete the Month 1 debit via API and verify Month 2 opening balance updates dynamically
        del_res = api_client.delete(f"/api/delete/expense/{debit_id}/")
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)

        feb_res_after = bearer_client.get("/api/transactions/monthly-summary?year=2026&month=2")
        self.assertEqual(feb_res_after.status_code, status.HTTP_200_OK)
        self.assertEqual(feb_res_after.data["opening_balance"], "5000.00")
        self.assertEqual(feb_res_after.data["closing_balance"], "5000.00")
