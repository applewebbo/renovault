from decimal import Decimal
from pathlib import Path

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone


class Person(models.Model):
    """Person sharing renovation expenses."""

    name = models.CharField("Nome", max_length=80, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Persona"
        verbose_name_plural = "Persone"

    def __str__(self) -> str:
        return self.name


class Account(models.Model):
    """Bank or payment account (joint or personal)."""

    name = models.CharField("Nome conto", max_length=100, unique=True)
    iban = models.CharField("IBAN", max_length=34, blank=True)
    is_joint = models.BooleanField("Conto condiviso", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Conto"
        verbose_name_plural = "Conti"

    def __str__(self) -> str:
        return self.name


class Supplier(models.Model):
    """Supplier or contractor issuing renovation invoices."""

    name = models.CharField("Ragione sociale / Nome", max_length=120, unique=True)
    vat_number = models.CharField("Partita IVA", max_length=20, blank=True)
    iban = models.CharField("IBAN", max_length=34, blank=True)
    notes = models.TextField("Note", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Fornitore"
        verbose_name_plural = "Fornitori"

    def __str__(self) -> str:
        return self.name


class Expense(models.Model):
    """Renovation or furniture expense, paid individually or from a joint account."""

    class Category(models.TextChoices):
        RISTRUTTURAZIONE = "ristrutturazione", "Ristrutturazione"
        MOBILI = "mobili", "Mobili (Bonus Mobili)"

    title = models.CharField("Descrizione", max_length=160)
    invoice_number = models.CharField("Numero fattura", max_length=60, blank=True)
    supplier = models.ForeignKey(
        Supplier,
        verbose_name="Fornitore",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="expenses",
    )
    amount = models.DecimalField(
        "Importo (€)",
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    date = models.DateField("Data fattura", default=timezone.localdate)
    payment_date = models.DateField("Data pagamento", null=True, blank=True)
    category = models.CharField(
        "Categoria",
        max_length=20,
        choices=Category.choices,
        default=Category.RISTRUTTURAZIONE,
    )
    paid_by = models.ForeignKey(
        Person,
        verbose_name="Pagato da (Persona)",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="expenses",
    )
    deducted_by = models.ForeignKey(
        Person,
        verbose_name="Detratta da",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="deducted_expenses",
    )
    payment_account = models.ForeignKey(
        Account,
        verbose_name="Conto di pagamento",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="expenses",
    )
    deduction_rate = models.DecimalField(
        "Aliquota detrazione (%)",
        max_digits=5,
        decimal_places=2,
        default=Decimal("50.00"),
        validators=[MinValueValidator(Decimal("0.00")), MaxValueValidator(Decimal("100.00"))],
    )
    notes = models.TextField("Note", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = "Spesa"
        verbose_name_plural = "Spese"

    def __str__(self) -> str:
        return f"{self.title} ({self.amount} €)"

    @property
    def is_paid(self) -> bool:
        """Return True when the invoice has a recorded payment date."""
        return self.payment_date is not None

    @property
    def payer_label(self) -> str:
        """Return the payer's name, account name, or 'Condivisa'."""
        if not self.is_paid:
            return "Da pagare"
        if self.paid_by:
            return self.paid_by.name
        if self.payment_account:
            return self.payment_account.name
        return "Condivisa"

    @property
    def deduction_label(self) -> str:
        """Return the deduction beneficiary's name or 'Condivisa'."""
        if self.deducted_by:
            return self.deducted_by.name
        return "Condivisa"


class DeductionRate(models.Model):
    """Configured IRPEF deduction rate per year and category."""

    year = models.PositiveIntegerField(
        "Anno",
        validators=[MinValueValidator(2000), MaxValueValidator(2100)],
    )
    category = models.CharField(
        "Categoria",
        max_length=20,
        choices=Expense.Category.choices,
    )
    rate = models.DecimalField(
        "Aliquota (%)",
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00")), MaxValueValidator(Decimal("100.00"))],
    )

    class Meta:
        ordering = ["year", "category"]
        unique_together = ("year", "category")
        verbose_name = "Aliquota detrazione"
        verbose_name_plural = "Aliquote detrazione"

    def __str__(self) -> str:
        return f"{self.get_category_display()} {self.year}: {self.rate}%"


DEFAULT_PROJECT_TITLE = "Progetto Ristrutturazione"


class ProjectSettings(models.Model):
    """Singleton configuration for general renovation project metadata."""

    title = models.CharField(
        "Titolo progetto",
        max_length=120,
        default=DEFAULT_PROJECT_TITLE,
    )

    class Meta:
        verbose_name = "Impostazioni progetto"
        verbose_name_plural = "Impostazioni progetto"

    def __str__(self) -> str:
        return self.title

    @classmethod
    def get_solo(cls) -> ProjectSettings:
        """Return the singleton project settings row, creating it if needed."""
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class GoogleSyncSettings(models.Model):
    """Singleton configuration for one-way Google Sheets synchronization."""

    spreadsheet_id = models.CharField("ID o URL Google Sheet", max_length=255, blank=True)
    auto_sync = models.BooleanField("Sincronizzazione automatica", default=True)
    pending_sync = models.BooleanField("Sincronizzazione in sospeso", default=False)
    last_synced_at = models.DateTimeField("Ultima sincronizzazione", null=True, blank=True)
    last_status = models.CharField("Stato", max_length=255, blank=True)

    class Meta:
        verbose_name = "Sincronizzazione Google Sheets"
        verbose_name_plural = "Sincronizzazione Google Sheets"

    def __str__(self) -> str:
        return f"Google Sheet ({self.spreadsheet_id or 'non configurato'})"

    @classmethod
    def get_solo(cls) -> GoogleSyncSettings:
        """Return the singleton settings row, creating it if needed."""
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class Deadline(models.Model):
    """Renovation deadline (payment, permit, or work milestone)."""

    class Category(models.TextChoices):
        PAGAMENTO = "pagamento", "Pagamento"
        PRATICA = "pratica", "Pratica / Permesso"
        LAVORI = "lavori", "Lavori / Consegna"
        ALTRO = "altro", "Altro"

    title = models.CharField("Titolo", max_length=160)
    due_date = models.DateField("Scadenza")
    category = models.CharField(
        "Categoria",
        max_length=20,
        choices=Category.choices,
        default=Category.PAGAMENTO,
    )
    amount = models.DecimalField(
        "Importo (€)",
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    is_completed = models.BooleanField("Completata", default=False)
    notes = models.TextField("Note", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["is_completed", "due_date", "-id"]
        verbose_name = "Scadenza"
        verbose_name_plural = "Scadenze"

    def __str__(self) -> str:
        return f"{self.title} ({self.due_date})"

    @property
    def is_overdue(self) -> bool:
        """Return True when the deadline is past due and not completed."""
        return not self.is_completed and self.due_date < timezone.localdate()


class Document(models.Model):
    """Renovation document stored locally (invoice, permit, quote, floorplan)."""

    class Category(models.TextChoices):
        PREVENTIVO = "preventivo", "Preventivo"
        FATTURA = "fattura", "Fattura"
        BONIFICO = "bonifico", "Bonifico parlante"
        PRATICA = "pratica", "Pratica / CILA"
        TECNICO = "tecnico", "Planimetria / Scheda tecnica"
        ALTRO = "altro", "Altro"

    title = models.CharField("Titolo", max_length=160)
    category = models.CharField(
        "Categoria",
        max_length=20,
        choices=Category.choices,
        default=Category.FATTURA,
    )
    file = models.FileField("File", upload_to="documents/%Y/%m/")
    document_date = models.DateField("Data", default=timezone.localdate)
    amount = models.DecimalField(
        "Importo (€)",
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    linked_expense = models.ForeignKey(
        Expense,
        verbose_name="Spesa collegata",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="documents",
    )
    notes = models.TextField("Note", blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-document_date", "-id"]
        verbose_name = "Documento"
        verbose_name_plural = "Documenti"

    def __str__(self) -> str:
        return self.title

    @property
    def filename(self) -> str:
        """Return the base filename without directory prefix."""
        return Path(self.file.name).name

    @property
    def file_extension(self) -> str:
        """Return uppercase file extension without dot, or 'FILE'."""
        ext = Path(self.file.name).suffix.lstrip(".").upper()
        return ext or "FILE"


@receiver(post_delete, sender=Document)
def _delete_document_file_on_delete(sender, instance: Document, **kwargs) -> None:
    """Remove the stored file from disk when a Document record is deleted."""
    if instance.file:
        instance.file.delete(save=False)
