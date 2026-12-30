from datetime import date

from django.conf import settings
from django.db import transaction
from django.db.models import Count, ProtectedError
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from core.forms import (
    AccountForm,
    DeadlineForm,
    DeductionRateForm,
    DocumentForm,
    ExpenseForm,
    ExpenseUpdateForm,
    GoogleSyncForm,
    PersonForm,
    ProjectSettingsForm,
    SupplierForm,
)
from core.models import (
    Account,
    Deadline,
    DeductionRate,
    Document,
    Expense,
    GoogleSyncSettings,
    Person,
    ProjectSettings,
    Supplier,
)
from core.services import calculate_expenses_summary, get_deduction_rate, suggest_deduction_rate
from core.sheets_sync import (
    extract_spreadsheet_id,
    get_service_account_email,
    import_from_google_sheets,
    sync_if_enabled,
    sync_to_google_sheets,
)
from core.updater import (
    UpdateError,
    apply_staged_update_and_restart,
    check_for_update,
    download_and_stage_update,
    get_app_bundle_path,
)


def _workspace_context(
    *,
    expense_form: ExpenseForm | None = None,
    error_message: str = "",
) -> dict:
    expenses = list(
        Expense.objects.select_related("paid_by", "deducted_by", "supplier", "payment_account")
        .prefetch_related("documents")
        .all()
    )
    rates_map = {(r.year, r.category): r.rate for r in DeductionRate.objects.all()}
    for exp in expenses:
        ref_date = exp.payment_date or exp.date
        exp.effective_rate = rates_map.get(  # type: ignore[attr-defined]
            (ref_date.year, exp.category),
            suggest_deduction_rate(exp.category, ref_date),
        )
        docs = list(exp.documents.all())
        exp.invoice_doc = next(  # type: ignore[attr-defined]
            (d for d in docs if d.category == Document.Category.FATTURA), None
        )
        exp.receipt_doc = next(  # type: ignore[attr-defined]
            (d for d in docs if d.category == Document.Category.BONIFICO), None
        )
    return {
        "summary": calculate_expenses_summary(),
        "expenses": expenses,
        "people": Person.objects.all(),
        "accounts": Account.objects.all(),
        "suppliers": Supplier.objects.all(),
        "today": timezone.localdate().isoformat(),
        "expense_form": expense_form or ExpenseForm(),
        "error_message": error_message,
    }


def _render_workspace(request: HttpRequest, **kwargs) -> HttpResponse:
    context = _workspace_context(**kwargs)
    if request.htmx:
        return render(request, "core/partials/expenses-workspace-partial.html", context)
    return redirect("expenses")


@require_GET
def home(request: HttpRequest) -> HttpResponse:
    """Render the main renovation dashboard."""
    open_deadlines = Deadline.objects.filter(is_completed=False)
    documents = Document.objects.all()
    return render(
        request,
        "core/dashboard.html",
        {
            "project_title": ProjectSettings.get_solo().title,
            "summary": calculate_expenses_summary(),
            "open_deadlines_count": open_deadlines.count(),
            "upcoming_deadlines": open_deadlines[:3],
            "documents_count": documents.count(),
            "recent_documents": documents.exclude(category=Document.Category.BONIFICO)[:5],
        },
    )


@require_GET
def expenses_view(request: HttpRequest) -> HttpResponse:
    """Render the shared expenses, balances, and 10-year tax deduction workspace."""
    return render(request, "core/expenses.html", _workspace_context())


@require_POST
def expense_create(request: HttpRequest) -> HttpResponse:
    """Create a renovation or furniture expense with mandatory invoice and optional receipt."""
    form = ExpenseForm(request.POST, request.FILES)
    if form.is_valid():
        with transaction.atomic():
            expense = form.save()
            Document.objects.create(
                title=f"Fattura — {expense.title}",
                category=Document.Category.FATTURA,
                document_date=expense.date,
                amount=expense.amount,
                file=form.cleaned_data["invoice_file"],
                linked_expense=expense,
                notes=expense.notes,
            )
            if expense.is_paid and form.cleaned_data.get("receipt_file"):
                Document.objects.create(
                    title=f"Bonifico — {expense.title}",
                    category=Document.Category.BONIFICO,
                    document_date=expense.payment_date,
                    amount=expense.amount,
                    file=form.cleaned_data["receipt_file"],
                    linked_expense=expense,
                    notes=expense.notes,
                )
        sync_if_enabled()
        return _render_workspace(request)
    return _render_workspace(request, expense_form=form)


@require_POST
def expense_mark_paid(request: HttpRequest, pk: int) -> HttpResponse:
    """Record payment date, payer, account, and mandatory transfer receipt for an unpaid invoice."""
    expense = get_object_or_404(Expense, pk=pk)
    receipt_file = request.FILES.get("receipt_file")
    if receipt_file is None:
        return _render_workspace(
            request,
            error_message="Carica la ricevuta del bonifico parlante per segnare la fattura come pagata.",
        )

    payment_date_raw = request.POST.get("payment_date")
    payment_date = (
        date.fromisoformat(payment_date_raw) if payment_date_raw else timezone.localdate()
    )
    paid_by_id = request.POST.get("paid_by") or None
    deducted_by_id = request.POST.get("deducted_by") or None
    account_id = request.POST.get("payment_account") or None

    with transaction.atomic():
        expense.payment_date = payment_date
        expense.paid_by_id = int(paid_by_id) if paid_by_id else None
        if "deducted_by" in request.POST:
            expense.deducted_by_id = int(deducted_by_id) if deducted_by_id else None
        expense.payment_account_id = int(account_id) if account_id else None
        expense.deduction_rate = get_deduction_rate(expense.category, payment_date)
        expense.save(
            update_fields=[
                "payment_date",
                "paid_by",
                "deducted_by",
                "payment_account",
                "deduction_rate",
            ]
        )
        Document.objects.create(
            title=f"Bonifico — {expense.title}",
            category=Document.Category.BONIFICO,
            document_date=payment_date,
            amount=expense.amount,
            file=receipt_file,
            linked_expense=expense,
            notes=expense.notes,
        )
    sync_if_enabled()
    return _render_workspace(request)


def _upsert_expense_document(
    expense: Expense,
    *,
    category: str,
    title: str,
    document_date: date,
    uploaded_file=None,
) -> None:
    """Create, update metadata, or replace the file of a linked expense document."""
    doc = expense.documents.filter(category=category).first()
    if uploaded_file is not None:
        if doc is not None:
            if doc.file:
                doc.file.delete(save=False)
            doc.file = uploaded_file
            doc.title = title
            doc.document_date = document_date
            doc.amount = expense.amount
            doc.notes = expense.notes
            doc.save()
        else:
            Document.objects.create(
                title=title,
                category=category,
                document_date=document_date,
                amount=expense.amount,
                file=uploaded_file,
                linked_expense=expense,
                notes=expense.notes,
            )
    elif doc is not None:
        doc.title = title
        doc.document_date = document_date
        doc.amount = expense.amount
        doc.notes = expense.notes
        doc.save(update_fields=["title", "document_date", "amount", "notes"])


@require_POST
def expense_update(request: HttpRequest, pk: int) -> HttpResponse:
    """Update all fields of an expense and optionally replace its attached documents."""
    expense = get_object_or_404(Expense, pk=pk)
    form = ExpenseUpdateForm(request.POST, request.FILES, instance=expense)
    if form.is_valid():
        with transaction.atomic():
            expense = form.save()
            _upsert_expense_document(
                expense,
                category=Document.Category.FATTURA,
                title=f"Fattura — {expense.title}",
                document_date=expense.date,
                uploaded_file=form.cleaned_data.get("invoice_file"),
            )
            if expense.is_paid and expense.payment_date is not None:
                _upsert_expense_document(
                    expense,
                    category=Document.Category.BONIFICO,
                    title=f"Bonifico — {expense.title}",
                    document_date=expense.payment_date,
                    uploaded_file=form.cleaned_data.get("receipt_file"),
                )
            else:
                for old_receipt in expense.documents.filter(category=Document.Category.BONIFICO):
                    old_receipt.delete()
        sync_if_enabled()
        return _render_workspace(request)

    error_messages = [str(err) for errors in form.errors.values() for err in errors]
    return _render_workspace(request, error_message=" ".join(error_messages))


@require_POST
def expense_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete an expense."""
    expense = get_object_or_404(Expense, pk=pk)
    expense.delete()
    sync_if_enabled()
    return _render_workspace(request)


def _settings_context(
    *,
    person_form: PersonForm | None = None,
    account_form: AccountForm | None = None,
    supplier_form: SupplierForm | None = None,
    deduction_rate_form: DeductionRateForm | None = None,
    project_settings_form: ProjectSettingsForm | None = None,
    error_message: str = "",
) -> dict:
    configured_rates = list(DeductionRate.objects.all())
    rates_by_key = {(r.year, r.category): r for r in configured_rates}
    years = sorted({2025, 2026, 2027, *(r.year for r in configured_rates)})
    rate_matrix = []
    for yr in years:
        ref = date(yr, 1, 1)
        r_rule = rates_by_key.get((yr, Expense.Category.RISTRUTTURAZIONE))
        m_rule = rates_by_key.get((yr, Expense.Category.MOBILI))
        rate_matrix.append(
            {
                "year": yr,
                "ristr_rate": r_rule.rate
                if r_rule
                else suggest_deduction_rate(Expense.Category.RISTRUTTURAZIONE, ref),
                "ristr_rule": r_rule,
                "mobili_rate": m_rule.rate
                if m_rule
                else suggest_deduction_rate(Expense.Category.MOBILI, ref),
                "mobili_rule": m_rule,
            }
        )

    sync_cfg = GoogleSyncSettings.get_solo()
    default_sync_form = GoogleSyncForm(
        initial={
            "spreadsheet_id": sync_cfg.spreadsheet_id,
            "auto_sync": sync_cfg.auto_sync,
        }
    )

    return {
        "people": Person.objects.annotate(expense_count=Count("expenses")).all(),
        "accounts": Account.objects.all(),
        "suppliers": Supplier.objects.all(),
        "deduction_rates": configured_rates,
        "rate_matrix": rate_matrix,
        "sync_cfg": sync_cfg,
        "service_account_email": get_service_account_email(),
        "project_settings_form": project_settings_form
        or ProjectSettingsForm(instance=ProjectSettings.get_solo()),
        "google_sync_form": default_sync_form,
        "person_form": person_form or PersonForm(),
        "account_form": account_form or AccountForm(),
        "supplier_form": supplier_form or SupplierForm(),
        "deduction_rate_form": deduction_rate_form or DeductionRateForm(),
        "error_message": error_message,
    }


def _render_settings(request: HttpRequest, **kwargs) -> HttpResponse:
    context = _settings_context(**kwargs)
    if request.htmx:
        return render(request, "core/partials/settings-workspace-partial.html", context)
    return redirect("settings_page")


@require_GET
def settings_view(request: HttpRequest) -> HttpResponse:
    """Render the dedicated settings page for people, accounts, and suppliers."""
    return render(request, "core/settings.html", _settings_context())


@require_POST
def person_create(request: HttpRequest) -> HttpResponse:
    """Create a person sharing renovation expenses."""
    form = PersonForm(request.POST)
    if form.is_valid():
        form.save()
        return _render_settings(request)
    return _render_settings(request, person_form=form)


@require_POST
def person_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete a person after transferring or deleting their linked expenses."""
    person = get_object_or_404(Person, pk=pk)
    action = request.POST.get("action", "delete_expenses")
    target_id = request.POST.get("target_person")

    with transaction.atomic():
        if action == "transfer":
            if not target_id or int(target_id) == person.pk:
                return _render_settings(
                    request,
                    error_message="Seleziona un'altra persona valida a cui trasferire le spese.",
                )
            target = get_object_or_404(Person, pk=int(target_id))
            Expense.objects.filter(paid_by=person).update(paid_by=target)
            Expense.objects.filter(deducted_by=person).update(deducted_by=target)
        else:
            Expense.objects.filter(paid_by=person).delete()
            Expense.objects.filter(deducted_by=person).update(deducted_by=None)
        person.delete()

    return _render_settings(request)


@require_POST
def account_create(request: HttpRequest) -> HttpResponse:
    """Create a bank or payment account."""
    form = AccountForm(request.POST)
    if form.is_valid():
        form.save()
        sync_if_enabled()
        return _render_settings(request)
    return _render_settings(request, account_form=form)


@require_POST
def account_update(request: HttpRequest, pk: int) -> HttpResponse:
    """Update an existing bank or payment account."""
    account = get_object_or_404(Account, pk=pk)
    form = AccountForm(request.POST, instance=account)
    if form.is_valid():
        form.save()
        sync_if_enabled()
        return _render_settings(request)
    return _render_settings(request, error_message="Inserisci un nome valido per il conto.")


@require_POST
def account_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete an account if no expenses are linked to it."""
    account = get_object_or_404(Account, pk=pk)
    try:
        account.delete()
        return _render_settings(request)
    except ProtectedError:
        return _render_settings(
            request,
            error_message=f"Impossibile eliminare il conto {account.name}: ha già spese collegate.",
        )


@require_POST
def supplier_create(request: HttpRequest) -> HttpResponse:
    """Create a supplier."""
    form = SupplierForm(request.POST)
    if form.is_valid():
        form.save()
        return _render_settings(request)
    return _render_settings(request, supplier_form=form)


@require_POST
def supplier_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete a supplier if no expenses are linked to it."""
    supplier = get_object_or_404(Supplier, pk=pk)
    try:
        supplier.delete()
        return _render_settings(request)
    except ProtectedError:
        return _render_settings(
            request,
            error_message=f"Impossibile eliminare il fornitore {supplier.name}: ha già fatture collegate.",
        )


@require_POST
def deduction_rate_save(request: HttpRequest) -> HttpResponse:
    """Create or update an annual deduction rate for a category."""
    form = DeductionRateForm(request.POST)
    if form.is_valid():
        DeductionRate.objects.update_or_create(
            year=form.cleaned_data["year"],
            category=form.cleaned_data["category"],
            defaults={"rate": form.cleaned_data["rate"]},
        )
        return _render_settings(request)
    return _render_settings(request, deduction_rate_form=form)


@require_POST
def deduction_rate_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete a configured annual deduction rate."""
    rule = get_object_or_404(DeductionRate, pk=pk)
    rule.delete()
    sync_if_enabled()
    return _render_settings(request)


@require_POST
def project_settings_save(request: HttpRequest) -> HttpResponse:
    """Save the editable renovation project title."""
    form = ProjectSettingsForm(request.POST, instance=ProjectSettings.get_solo())
    if form.is_valid():
        form.save()
        return _render_settings(request)
    return _render_settings(request, project_settings_form=form)


@require_POST
def google_sync_save(request: HttpRequest) -> HttpResponse:
    """Save Google Sheets spreadsheet ID, auto-sync toggle, and Service Account JSON."""
    form = GoogleSyncForm(request.POST, request.FILES)
    if form.is_valid():
        cfg = GoogleSyncSettings.get_solo()
        cfg.spreadsheet_id = extract_spreadsheet_id(form.cleaned_data["spreadsheet_id"])
        cfg.auto_sync = form.cleaned_data["auto_sync"]
        cfg.save(update_fields=["spreadsheet_id", "auto_sync"])

        creds_file = form.cleaned_data.get("credentials_file")
        if creds_file is not None:
            settings.GOOGLE_CREDENTIALS_PATH.parent.mkdir(parents=True, exist_ok=True)
            settings.GOOGLE_CREDENTIALS_PATH.write_bytes(creds_file.read())
    return _render_settings(request)


@require_POST
def google_sync_now(request: HttpRequest) -> HttpResponse:
    """Trigger an immediate one-way sync to Google Sheets."""
    ok, msg = sync_to_google_sheets(force=True)
    return _render_settings(request, error_message="" if ok else msg)


@require_POST
def google_import_now(request: HttpRequest) -> HttpResponse:
    """Import data from an existing Google Sheet into the local SQLite database."""
    ok, msg = import_from_google_sheets()
    return _render_settings(request, error_message="" if ok else msg)


@require_GET
def google_sync_status(request: HttpRequest) -> JsonResponse:
    """Return current Google Sheets sync configuration and pending status."""
    cfg = GoogleSyncSettings.get_solo()
    configured = bool(
        cfg.auto_sync
        and extract_spreadsheet_id(cfg.spreadsheet_id)
        and settings.GOOGLE_CREDENTIALS_PATH.exists()
    )
    return JsonResponse(
        {
            "sync_configured": configured,
            "pending_sync": cfg.pending_sync if configured else False,
            "last_status": cfg.last_status,
            "last_synced_at": cfg.last_synced_at.isoformat() if cfg.last_synced_at else None,
        }
    )


@require_POST
def google_sync_flush(request: HttpRequest) -> JsonResponse:
    """Force an immediate Google Sheets sync and return JSON status for the banner."""
    ok, msg = sync_to_google_sheets(force=True)
    cfg = GoogleSyncSettings.get_solo()
    return JsonResponse(
        {
            "ok": ok,
            "status": msg,
            "pending_sync": cfg.pending_sync,
            "last_synced_at": cfg.last_synced_at.isoformat() if cfg.last_synced_at else None,
        }
    )


def _deadlines_context(*, deadline_form: DeadlineForm | None = None) -> dict:
    deadlines = Deadline.objects.all()
    return {
        "deadlines": deadlines,
        "open_count": deadlines.filter(is_completed=False).count(),
        "completed_count": deadlines.filter(is_completed=True).count(),
        "deadline_form": deadline_form or DeadlineForm(),
    }


def _render_deadlines(request: HttpRequest, **kwargs) -> HttpResponse:
    context = _deadlines_context(**kwargs)
    if request.htmx:
        return render(request, "core/partials/deadlines-workspace-partial.html", context)
    return redirect("deadlines")


@require_GET
def deadlines_view(request: HttpRequest) -> HttpResponse:
    """Render the deadlines management workspace."""
    return render(request, "core/deadlines.html", _deadlines_context())


@require_POST
def deadline_create(request: HttpRequest) -> HttpResponse:
    """Create a renovation deadline."""
    form = DeadlineForm(request.POST)
    if form.is_valid():
        form.save()
        sync_if_enabled()
        return _render_deadlines(request)
    return _render_deadlines(request, deadline_form=form)


@require_POST
def deadline_toggle(request: HttpRequest, pk: int) -> HttpResponse:
    """Toggle completed status for a deadline."""
    deadline = get_object_or_404(Deadline, pk=pk)
    deadline.is_completed = not deadline.is_completed
    deadline.save(update_fields=["is_completed"])
    sync_if_enabled()
    return _render_deadlines(request)


@require_POST
def deadline_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete a deadline."""
    deadline = get_object_or_404(Deadline, pk=pk)
    deadline.delete()
    sync_if_enabled()
    return _render_deadlines(request)


def _documents_context(*, document_form: DocumentForm | None = None) -> dict:
    documents = Document.objects.select_related("linked_expense").all()
    return {
        "documents": documents,
        "documents_count": documents.count(),
        "people": Person.objects.all(),
        "accounts": Account.objects.all(),
        "today": timezone.localdate().isoformat(),
        "document_form": document_form or DocumentForm(),
    }


def _render_documents(request: HttpRequest, **kwargs) -> HttpResponse:
    context = _documents_context(**kwargs)
    if request.htmx:
        return render(request, "core/partials/documents-workspace-partial.html", context)
    return redirect("documents")


@require_GET
def documents_view(request: HttpRequest) -> HttpResponse:
    """Render the document archive workspace."""
    return render(request, "core/documents.html", _documents_context())


@require_POST
def document_create(request: HttpRequest) -> HttpResponse:
    """Upload and save a renovation document."""
    form = DocumentForm(request.POST, request.FILES)
    if form.is_valid():
        form.save()
        sync_if_enabled()
        return _render_documents(request)
    return _render_documents(request, document_form=form)


@require_POST
def document_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete a document and its stored file."""
    doc = get_object_or_404(Document, pk=pk)
    doc.file.delete(save=False)
    doc.delete()
    sync_if_enabled()
    return _render_documents(request)


@require_POST
def document_pay(request: HttpRequest, pk: int) -> HttpResponse:
    """Create a paid Expense from an invoice Document and link them."""
    doc = get_object_or_404(Document, pk=pk)
    if doc.amount is not None and doc.linked_expense is None:
        payment_date_raw = request.POST.get("payment_date")
        payment_date = (
            date.fromisoformat(payment_date_raw) if payment_date_raw else timezone.localdate()
        )
        paid_by_id = request.POST.get("paid_by") or None
        account_id = request.POST.get("payment_account") or None
        category = request.POST.get("category") or Expense.Category.RISTRUTTURAZIONE

        expense = Expense.objects.create(
            title=doc.title,
            amount=doc.amount,
            date=doc.document_date,
            payment_date=payment_date,
            category=category,
            paid_by_id=int(paid_by_id) if paid_by_id else None,
            payment_account_id=int(account_id) if account_id else None,
            deduction_rate=get_deduction_rate(category, payment_date),
            notes=doc.notes,
        )
        doc.linked_expense = expense
        doc.save(update_fields=["linked_expense"])
        sync_if_enabled()
    return _render_documents(request)


@require_POST
def update_check(request: HttpRequest) -> JsonResponse:
    """Force-refresh GitHub Releases update status."""
    info = check_for_update(force=True)
    if info is None:
        return JsonResponse(
            {"ok": False, "error": "Impossibile verificare gli aggiornamenti."}, status=503
        )
    return JsonResponse(
        {
            "ok": True,
            "update_available": info.update_available,
            "latest_version": info.latest_version,
            "release_url": info.release_url,
        }
    )


@require_POST
def update_apply(request: HttpRequest) -> JsonResponse:
    """Download, stage, and apply an update when running inside Renovault.app."""
    bundle_path = get_app_bundle_path()
    if bundle_path is None:
        return JsonResponse(
            {
                "ok": False,
                "error": "L'aggiornamento automatico è disponibile solo in Renovault.app.",
            },
            status=400,
        )

    info = check_for_update(force=True)
    if info is None or not info.update_available or not info.download_url:
        return JsonResponse(
            {"ok": False, "error": "Nessun aggiornamento disponibile per macOS."},
            status=400,
        )

    try:
        staged_app = download_and_stage_update(info.download_url)
        apply_staged_update_and_restart(staged_app, bundle_path)
    except UpdateError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=502)

    return JsonResponse({"ok": True, "restarting": True})
