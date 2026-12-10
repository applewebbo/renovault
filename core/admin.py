from django.contrib import admin

from core.models import (
    Account,
    Deadline,
    DeductionRate,
    Document,
    Expense,
    GoogleSyncSettings,
    Person,
    Supplier,
)


@admin.register(Person)
class PersonAdmin(admin.ModelAdmin):
    list_display = ("name", "created_at")
    search_fields = ("name",)


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ("name", "iban", "is_joint")
    search_fields = ("name", "iban")


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    list_display = ("name", "vat_number", "iban")
    search_fields = ("name", "vat_number")


@admin.register(DeductionRate)
class DeductionRateAdmin(admin.ModelAdmin):
    list_display = ("year", "category", "rate")
    list_filter = ("year", "category")


@admin.register(GoogleSyncSettings)
class GoogleSyncSettingsAdmin(admin.ModelAdmin):
    list_display = ("spreadsheet_id", "auto_sync", "last_synced_at", "last_status")


@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "invoice_number",
        "supplier",
        "category",
        "amount",
        "date",
        "payment_date",
        "paid_by",
    )
    list_filter = ("category", "paid_by", "supplier", "date", "payment_date")
    search_fields = ("title", "invoice_number", "notes")
    list_select_related = ("paid_by", "supplier", "payment_account")


@admin.register(Deadline)
class DeadlineAdmin(admin.ModelAdmin):
    list_display = ("title", "due_date", "category", "amount", "is_completed")
    list_filter = ("is_completed", "category", "due_date")
    search_fields = ("title", "notes")


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ("title", "category", "document_date", "file")
    list_filter = ("category", "document_date")
    search_fields = ("title", "notes")
