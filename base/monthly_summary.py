from datetime import date
from decimal import Decimal

from django.db.models import DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from .models import Expense

ZERO = Decimal("0.00")
QUANTIZE_CENT = Decimal("0.01")
AMOUNT_OUTPUT_FIELD = DecimalField(max_digits=14, decimal_places=2)


def get_month_boundaries(year: int, month: int) -> tuple[date, date]:
    """Return [month_start, next_month_start) dates, handling December -> January rollover."""
    if not 1 <= month <= 12:
        raise ValueError("Month must be between 1 and 12.")

    month_start = date(year, month, 1)
    if month == 12:
        next_month_start = date(year + 1, 1, 1)
    else:
        next_month_start = date(year, month + 1, 1)
    return month_start, next_month_start


def _conditional_sum(condition: Q) -> Coalesce:
    return Coalesce(
        Sum("amount", filter=condition, output_field=AMOUNT_OUTPUT_FIELD),
        Value(ZERO, output_field=AMOUNT_OUTPUT_FIELD),
        output_field=AMOUNT_OUTPUT_FIELD,
    )


def get_monthly_balance_summary(user, year: int | None = None, month: int | None = None) -> dict:
    """
    Compute dynamic carry-forward balances for a user's requested (year, month)
    using a single conditional aggregation query over Expense.
    """
    if year is None or month is None:
        today = timezone.localdate()
        year = today.year if year is None else year
        month = today.month if month is None else month

    month_start, next_month_start = get_month_boundaries(year, month)

    totals = Expense.objects.filter(
        user=user,
        date__lt=next_month_start,
    ).aggregate(
        prev_credit=_conditional_sum(Q(date__lt=month_start, transaction_type="CREDIT")),
        prev_debit=_conditional_sum(Q(date__lt=month_start, transaction_type="DEBIT")),
        month_credit=_conditional_sum(
            Q(date__gte=month_start, date__lt=next_month_start, transaction_type="CREDIT")
        ),
        month_debit=_conditional_sum(
            Q(date__gte=month_start, date__lt=next_month_start, transaction_type="DEBIT")
        ),
    )

    prev_credit = Decimal(totals["prev_credit"]).quantize(QUANTIZE_CENT)
    prev_debit = Decimal(totals["prev_debit"]).quantize(QUANTIZE_CENT)
    monthly_credit = Decimal(totals["month_credit"]).quantize(QUANTIZE_CENT)
    monthly_debit = Decimal(totals["month_debit"]).quantize(QUANTIZE_CENT)

    opening_balance = prev_credit - prev_debit
    monthly_net = monthly_credit - monthly_debit
    closing_balance = opening_balance + monthly_net

    return {
        "year": year,
        "month": month,
        "opening_balance": opening_balance,
        "monthly_credit": monthly_credit,
        "monthly_debit": monthly_debit,
        "monthly_net": monthly_net,
        "closing_balance": closing_balance,
    }
