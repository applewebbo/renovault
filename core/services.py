from collections import defaultdict
from collections.abc import Callable
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

from core.models import DeductionRate, Expense, Person

CATEGORY_CAPS: dict[str, Decimal] = {
    Expense.Category.RISTRUTTURAZIONE: Decimal("96000.00"),
    Expense.Category.MOBILI: Decimal("5000.00"),
}
DEDUCTION_YEARS = 10
TWO_PLACES = Decimal("0.01")
SUPPLIER_CHART_PALETTE = [
    "#2c4a6e",
    "#b84a2d",
    "#4f6d5a",
    "#b88c2e",
    "#6b5b7b",
    "#3d7a80",
    "#8c564b",
    "#5c6b73",
]


def suggest_deduction_rate(
    category: str,
    invoice_date: date,
    is_primary_residence: bool = True,
) -> Decimal:
    """Return statutory Italian IRPEF deduction rate based on category and year."""
    if category == Expense.Category.MOBILI:
        return Decimal("50.00")

    if invoice_date.year <= 2026:
        return Decimal("50.00") if is_primary_residence else Decimal("36.00")
    return Decimal("36.00") if is_primary_residence else Decimal("30.00")


def get_deduction_rate(category: str, target_date: date) -> Decimal:
    """Return configured rate for (year, category) or fall back to statutory default."""
    rule = DeductionRate.objects.filter(year=target_date.year, category=category).first()
    if rule is not None:
        return rule.rate
    return suggest_deduction_rate(category, target_date)


def _q2(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _compute_category_deductions(
    expenses: list[Expense],
    category: str,
    rates_map: dict[tuple[int, str], Decimal],
    people: list[Person],
) -> tuple[Decimal, Decimal, Decimal, dict[int, Decimal], dict[int, Decimal]]:
    """Return gross, eligible, total refund, per-year map, and per-person refund map."""
    cap = CATEGORY_CAPS[category]
    remaining_cap = cap
    gross = Decimal("0.00")
    eligible = Decimal("0.00")
    total_refund = Decimal("0.00")
    yearly_map: dict[int, Decimal] = defaultdict(lambda: Decimal("0.00"))
    refund_by_person: dict[int, Decimal] = {p.id: Decimal("0.00") for p in people}

    cat_expenses = sorted(
        (e for e in expenses if e.category == category and e.payment_date is not None),
        key=lambda e: (e.payment_date, e.id),
    )

    for exp in cat_expenses:
        gross += exp.amount
        eligible_part = min(exp.amount, remaining_cap)
        remaining_cap -= eligible_part
        eligible += eligible_part

        pay_date = exp.payment_date  # type: ignore[assignment]
        rate = rates_map.get(
            (pay_date.year, exp.category),  # type: ignore[union-attr]
            suggest_deduction_rate(exp.category, pay_date),
        )
        exp_refund = _q2(eligible_part * rate / Decimal("100"))
        total_refund += exp_refund
        if exp.deducted_by_id in refund_by_person:
            refund_by_person[exp.deducted_by_id] += exp_refund
        elif people:
            per_person_refund = exp_refund / Decimal(len(people))
            for person in people:
                refund_by_person[person.id] += per_person_refund

        annual_quote = _q2(exp_refund / Decimal(DEDUCTION_YEARS))
        first_year = pay_date.year + 1  # type: ignore[union-attr]
        for offset in range(DEDUCTION_YEARS):
            yearly_map[first_year + offset] += annual_quote

    return _q2(gross), _q2(eligible), _q2(total_refund), yearly_map, refund_by_person


def _compute_people_balances(
    expenses: list[Expense],
    people: list[Person],
    total_gross: Decimal,
    refund_by_person: dict[int, Decimal],
) -> tuple[list[dict], list[dict]]:
    """Compute per-person paid totals, net shares after deductions, and settlement transfers."""
    if not people:
        return [], []

    count = Decimal(len(people))
    direct_by_person: dict[int, Decimal] = {p.id: Decimal("0.00") for p in people}
    total_direct = Decimal("0.00")

    for exp in expenses:
        if exp.paid_by_id in direct_by_person:
            direct_by_person[exp.paid_by_id] += exp.amount
            total_direct += exp.amount

    fair_direct_share = total_direct / count
    fair_gross_share = _q2(total_gross / count)

    balances = []
    debtors = []
    creditors = []

    for person in people:
        paid = _q2(direct_by_person[person.id])
        balance = _q2(paid - fair_direct_share)
        person_refund = _q2(refund_by_person.get(person.id, Decimal("0.00")))
        balances.append(
            {
                "person": person,
                "direct_paid": paid,
                "gross_share": fair_gross_share,
                "net_share": _q2(fair_gross_share - person_refund),
                "balance": balance,
            }
        )
        if balance < Decimal("0.00"):
            debtors.append({"name": person.name, "amount": -balance})
        elif balance > Decimal("0.00"):
            creditors.append({"name": person.name, "amount": balance})

    settlements = []
    i, j = 0, 0
    while i < len(debtors) and j < len(creditors):
        transfer = min(debtors[i]["amount"], creditors[j]["amount"])
        if transfer > Decimal("0.00"):
            settlements.append(
                {
                    "from_person": debtors[i]["name"],
                    "to_person": creditors[j]["name"],
                    "amount": _q2(transfer),
                }
            )
        debtors[i]["amount"] -= transfer
        creditors[j]["amount"] -= transfer
        if debtors[i]["amount"] <= Decimal("0.00"):
            i += 1
        if creditors[j]["amount"] <= Decimal("0.00"):
            j += 1

    return balances, settlements


def _build_yearly_schedule(
    ristr_map: dict[int, Decimal],
    mobili_map: dict[int, Decimal],
    paid_expenses: list[Expense],
) -> tuple[list[dict], Decimal]:
    """Build the 10-year refund schedule and return it with the max annual value."""
    if paid_expenses:
        start_year = min(e.payment_date.year for e in paid_expenses if e.payment_date) + 1
    else:
        start_year = timezone.localdate().year + 1

    years = list(range(start_year, start_year + DEDUCTION_YEARS))
    schedule = []
    max_annual = Decimal("0.00")

    for year in years:
        r_val = _q2(ristr_map.get(year, Decimal("0.00")))
        m_val = _q2(mobili_map.get(year, Decimal("0.00")))
        tot = _q2(r_val + m_val)
        if tot > max_annual:
            max_annual = tot
        schedule.append(
            {
                "year": year,
                "ristrutturazione_refund": r_val,
                "mobili_refund": m_val,
                "total_refund": tot,
            }
        )

    for row in schedule:
        if max_annual > Decimal("0.00"):
            row["ristr_pct"] = float((row["ristrutturazione_refund"] / max_annual) * 100)
            row["mobili_pct"] = float((row["mobili_refund"] / max_annual) * 100)
            row["total_pct"] = float((row["total_refund"] / max_annual) * 100)
        else:
            row["ristr_pct"] = 0.0
            row["mobili_pct"] = 0.0
            row["total_pct"] = 0.0

    return schedule, max_annual


def _compute_cost_breakdown(
    expenses: list[Expense],
    label_fn: Callable[[Expense], str],
) -> list[dict]:
    """Aggregate total invoiced costs by a grouping label for pie chart rendering."""
    if not expenses:
        return []

    totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    counts: dict[str, int] = defaultdict(int)
    for exp in expenses:
        label = label_fn(exp)
        totals[label] += exp.amount
        counts[label] += 1

    grand_total = sum(totals.values(), Decimal("0.00"))
    ordered = sorted(totals.items(), key=lambda item: (-item[1], item[0]))

    breakdown = []
    cumulative_pct = 0.0
    for idx, (name, raw_amount) in enumerate(ordered):
        amount = _q2(raw_amount)
        pct = float((raw_amount / grand_total) * Decimal("100"))
        breakdown.append(
            {
                "name": name,
                "amount": amount,
                "count": counts[name],
                "percentage": pct,
                "pct_display": round(pct, 1),
                "color": SUPPLIER_CHART_PALETTE[idx % len(SUPPLIER_CHART_PALETTE)],
                "dash_array": f"{pct:.4f} {max(0.0, 100.0 - pct):.4f}",
                "dash_offset": f"{25.0 - cumulative_pct:.4f}",
            }
        )
        cumulative_pct += pct

    return breakdown


def _to_chart_payload(items: list[dict]) -> list[dict]:
    """Convert breakdown entries to JSON-serializable dicts for Chart.js."""
    return [
        {
            "name": item["name"],
            "amount": float(item["amount"]),
            "count": item["count"],
            "pct": item["pct_display"],
            "color": item["color"],
        }
        for item in items
    ]


def _compute_category_person_shares(
    refund_by_person: dict[int, Decimal], people: list[Person]
) -> list[dict]:
    """Return each person's 10-year and annual IRPEF refund for a category."""
    return [
        {
            "name": p.name,
            "total_refund": _q2(refund_by_person.get(p.id, Decimal("0.00"))),
            "annual_refund": _q2(
                refund_by_person.get(p.id, Decimal("0.00")) / Decimal(DEDUCTION_YEARS)
            ),
        }
        for p in people
    ]


def calculate_expenses_summary() -> dict:
    """Compute totals, unpaid invoices, category caps, 10-year refunds, and balances."""
    all_expenses = list(
        Expense.objects.select_related(
            "paid_by", "deducted_by", "supplier", "payment_account"
        ).all()
    )
    paid_expenses = [e for e in all_expenses if e.payment_date is not None]
    unpaid_expenses = [e for e in all_expenses if e.payment_date is None]
    people = list(Person.objects.all())
    rates_map = {(r.year, r.category): r.rate for r in DeductionRate.objects.all()}

    ristr_gross, ristr_eligible, ristr_refund, ristr_map, ristr_person_map = (
        _compute_category_deductions(
            paid_expenses, Expense.Category.RISTRUTTURAZIONE, rates_map, people
        )
    )
    mobili_gross, mobili_eligible, mobili_refund, mobili_map, mobili_person_map = (
        _compute_category_deductions(paid_expenses, Expense.Category.MOBILI, rates_map, people)
    )

    total_invoiced = _q2(sum((e.amount for e in all_expenses), Decimal("0.00")))
    total_unpaid = _q2(sum((e.amount for e in unpaid_expenses), Decimal("0.00")))
    total_gross = _q2(ristr_gross + mobili_gross)
    total_refund = _q2(ristr_refund + mobili_refund)
    total_net = _q2(total_gross - total_refund)
    joint_total = _q2(
        sum((e.amount for e in paid_expenses if e.paid_by_id is None), Decimal("0.00"))
    )
    total_refund_by_person = {
        p.id: ristr_person_map.get(p.id, Decimal("0.00"))
        + mobili_person_map.get(p.id, Decimal("0.00"))
        for p in people
    }

    people_balances, settlements = _compute_people_balances(
        paid_expenses, people, total_gross, total_refund_by_person
    )
    yearly_schedule, max_annual_refund = _build_yearly_schedule(
        ristr_map, mobili_map, paid_expenses
    )
    supplier_breakdown = _compute_cost_breakdown(
        all_expenses,
        lambda e: e.supplier.name if e.supplier else "Senza fornitore",
    )
    payer_breakdown = _compute_cost_breakdown(all_expenses, lambda e: e.payer_label)

    return {
        "expense_count": len(all_expenses),
        "unpaid_count": len(unpaid_expenses),
        "total_invoiced": total_invoiced,
        "total_unpaid": total_unpaid,
        "total_gross": total_gross,
        "total_refund": total_refund,
        "total_net": total_net,
        "joint_total": joint_total,
        "ristrutturazione_gross": ristr_gross,
        "ristrutturazione_eligible": ristr_eligible,
        "ristrutturazione_refund": ristr_refund,
        "ristrutturazione_net": _q2(ristr_gross - ristr_refund),
        "ristrutturazione_cap": CATEGORY_CAPS[Expense.Category.RISTRUTTURAZIONE],
        "ristrutturazione_person_shares": _compute_category_person_shares(ristr_person_map, people),
        "mobili_gross": mobili_gross,
        "mobili_eligible": mobili_eligible,
        "mobili_refund": mobili_refund,
        "mobili_net": _q2(mobili_gross - mobili_refund),
        "mobili_cap": CATEGORY_CAPS[Expense.Category.MOBILI],
        "mobili_person_shares": _compute_category_person_shares(mobili_person_map, people),
        "people_balances": people_balances,
        "settlements": settlements,
        "yearly_schedule": yearly_schedule,
        "max_annual_refund": max_annual_refund,
        "supplier_breakdown": supplier_breakdown,
        "payer_breakdown": payer_breakdown,
        "chart_data": {
            "supplier": _to_chart_payload(supplier_breakdown),
            "payer": _to_chart_payload(payer_breakdown),
        },
    }
