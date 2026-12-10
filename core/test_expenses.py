from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from core.models import Expense, Person
from core.services import calculate_expenses_summary


@pytest.mark.django_db
def test_person_creation_via_htmx(client):
    response = client.post(
        reverse("person_create"),
        data={"name": "Marco"},
        HTTP_HX_REQUEST="true",
    )

    assert response.status_code == 200
    assert Person.objects.filter(name="Marco").exists()
    assert "Marco" in response.content.decode()


@pytest.mark.django_db
def test_expense_creation_individual_and_joint_account(client):
    marco = Person.objects.create(name="Marco")

    res_direct = client.post(
        reverse("expense_create"),
        data={
            "title": "Demolizione tramezzi",
            "amount": "2000.00",
            "date": "2026-05-10",
            "payment_date": "2026-05-12",
            "category": Expense.Category.RISTRUTTURAZIONE,
            "paid_by": str(marco.pk),
            "deduction_rate": "50.00",
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_direct.status_code == 200

    res_joint = client.post(
        reverse("expense_create"),
        data={
            "title": "Divano soggiorno",
            "amount": "1000.00",
            "date": "2026-06-15",
            "payment_date": "2026-06-16",
            "category": Expense.Category.MOBILI,
            "paid_by": "",
            "deduction_rate": "50.00",
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_joint.status_code == 200

    assert Expense.objects.count() == 2
    direct = Expense.objects.get(title="Demolizione tramezzi")
    joint = Expense.objects.get(title="Divano soggiorno")
    assert direct.paid_by == marco
    assert joint.paid_by is None


@pytest.mark.django_db
def test_summary_splits_joint_and_individual_and_calculates_10_year_refunds():
    marco = Person.objects.create(name="Marco")
    giulia = Person.objects.create(name="Giulia")

    # Marco pays 2000 for Ristrutturazione (50% -> 1000 refund over 10y = 100/y)
    Expense.objects.create(
        title="Impianto elettrico",
        amount=Decimal("2000.00"),
        date=date(2026, 3, 1),
        payment_date=date(2026, 3, 2),
        category=Expense.Category.RISTRUTTURAZIONE,
        paid_by=marco,
        deduction_rate=Decimal("50.00"),
    )
    # Giulia pays 400 for Mobili (50% -> 200 refund over 10y = 20/y)
    Expense.objects.create(
        title="Lampade",
        amount=Decimal("400.00"),
        date=date(2026, 4, 1),
        payment_date=date(2026, 4, 2),
        category=Expense.Category.MOBILI,
        paid_by=giulia,
        deduction_rate=Decimal("50.00"),
    )
    # Conto comune pays 600 for Mobili (50% -> 300 refund over 10y = 30/y)
    Expense.objects.create(
        title="Tavolo",
        amount=Decimal("600.00"),
        date=date(2026, 5, 1),
        payment_date=date(2026, 5, 2),
        category=Expense.Category.MOBILI,
        paid_by=None,
        deduction_rate=Decimal("50.00"),
    )

    summary = calculate_expenses_summary()

    assert summary["total_gross"] == Decimal("3000.00")
    assert summary["ristrutturazione_gross"] == Decimal("2000.00")
    assert summary["mobili_gross"] == Decimal("1000.00")
    assert summary["joint_total"] == Decimal("600.00")

    # Refunds: 1000 (ristrutturazione) + 500 (mobili) = 1500
    assert summary["ristrutturazione_refund"] == Decimal("1000.00")
    assert summary["mobili_refund"] == Decimal("500.00")
    assert summary["total_refund"] == Decimal("1500.00")
    assert summary["total_net"] == Decimal("1500.00")

    # Settlement: Marco paid 2000, Giulia paid 400 -> direct total 2400 -> 1200 each -> Giulia owes Marco 800
    assert len(summary["settlements"]) == 1
    assert summary["settlements"][0]["from_person"] == "Giulia"
    assert summary["settlements"][0]["to_person"] == "Marco"
    assert summary["settlements"][0]["amount"] == Decimal("800.00")

    # 10-year schedule: 2027..2036, each year 100 (ristrutturazione) + 50 (mobili) = 150
    schedule = summary["yearly_schedule"]
    assert len(schedule) == 10
    assert schedule[0]["year"] == 2027
    assert schedule[-1]["year"] == 2036
    assert schedule[0]["ristrutturazione_refund"] == Decimal("100.00")
    assert schedule[0]["mobili_refund"] == Decimal("50.00")
    assert schedule[0]["total_refund"] == Decimal("150.00")


@pytest.mark.django_db
def test_deduction_respects_bonus_mobili_cap():
    Person.objects.create(name="Marco")
    Expense.objects.create(
        title="Cucina completa",
        amount=Decimal("8000.00"),
        date=date(2026, 5, 1),
        payment_date=date(2026, 5, 2),
        category=Expense.Category.MOBILI,
        paid_by=None,
        deduction_rate=Decimal("50.00"),
    )

    summary = calculate_expenses_summary()

    # Cap is 5000.00 -> 50% of 5000 = 2500.00 refund over 10 years
    assert summary["mobili_gross"] == Decimal("8000.00")
    assert summary["mobili_eligible"] == Decimal("5000.00")
    assert summary["mobili_refund"] == Decimal("2500.00")
    assert summary["total_net"] == Decimal("5500.00")


@pytest.mark.django_db
def test_expense_list_and_delete(client):
    expense = Expense.objects.create(
        title="Vernice",
        amount=Decimal("120.00"),
        date=date(2026, 7, 1),
        category=Expense.Category.RISTRUTTURAZIONE,
    )

    page_res = client.get(reverse("expenses"))
    assert page_res.status_code == 200
    assert "Vernice" in page_res.content.decode()

    del_res = client.post(
        reverse("expense_delete", args=[expense.pk]),
        HTTP_HX_REQUEST="true",
    )
    assert del_res.status_code == 200
    assert not Expense.objects.filter(pk=expense.pk).exists()


@pytest.mark.django_db
def test_person_delete_protected_and_success(client):
    marco = Person.objects.create(name="Marco")
    giulia = Person.objects.create(name="Giulia")
    exp = Expense.objects.create(
        title="Piastrelle",
        amount=Decimal("500.00"),
        date=date(2026, 6, 1),
        payment_date=date(2026, 6, 2),
        paid_by=marco,
    )
    assert str(marco) == "Marco"
    assert "Piastrelle" in str(exp)
    assert exp.payer_label == "Marco"

    # Transfer with invalid target shows error message
    res_bad_transfer = client.post(
        reverse("person_delete", args=[marco.pk]),
        data={"action": "transfer", "target_person": str(marco.pk)},
        HTTP_HX_REQUEST="true",
    )
    assert res_bad_transfer.status_code == 200
    assert Person.objects.filter(pk=marco.pk).exists()
    assert "Seleziona" in res_bad_transfer.content.decode()

    # Giulia has no expenses, so she can be deleted
    res_ok = client.post(
        reverse("person_delete", args=[giulia.pk]),
        data={"action": "delete_expenses"},
        HTTP_HX_REQUEST="true",
    )
    assert res_ok.status_code == 200
    assert not Person.objects.filter(pk=giulia.pk).exists()


@pytest.mark.django_db
def test_invalid_forms_and_non_htmx_redirect(client):
    # Invalid person form (empty name)
    res_bad_person = client.post(
        reverse("person_create"),
        data={"name": ""},
        HTTP_HX_REQUEST="true",
    )
    assert res_bad_person.status_code == 200

    # Invalid expense form (negative amount)
    res_bad_expense = client.post(
        reverse("expense_create"),
        data={"title": "Test", "amount": "-10"},
        HTTP_HX_REQUEST="true",
    )
    assert res_bad_expense.status_code == 200

    # Non-HTMX POST redirects to settings page
    res_redirect = client.post(reverse("person_create"), data={"name": "Luca"})
    assert res_redirect.status_code == 302
    assert res_redirect["Location"] == reverse("settings_page")
