from django import forms
from django.core.validators import MaxValueValidator, MinValueValidator

from core.models import Account, Deadline, Document, Expense, Person, ProjectSettings, Supplier
from core.services import get_deduction_rate


class PersonForm(forms.ModelForm):
    """Form to add a person sharing renovation expenses."""

    template_name = "core/forms/person_form.html"

    class Meta:
        model = Person
        fields = ["name"]
        widgets = {
            "name": forms.TextInput(
                attrs={
                    "class": "input input-bordered w-full",
                    "placeholder": "Es. Marco",
                }
            ),
        }


class AccountForm(forms.ModelForm):
    """Form to add a bank or joint account."""

    template_name = "core/forms/account_form.html"

    class Meta:
        model = Account
        fields = ["name", "iban", "is_joint"]
        widgets = {
            "name": forms.TextInput(
                attrs={
                    "class": "input input-bordered w-full",
                    "placeholder": "Es. Conto Cointestato Intesa",
                }
            ),
            "iban": forms.TextInput(
                attrs={
                    "class": "input input-bordered w-full font-mono text-sm",
                    "placeholder": "IT...",
                }
            ),
            "is_joint": forms.CheckboxInput(
                attrs={
                    "class": "checkbox checkbox-primary checkbox-sm",
                }
            ),
        }


class SupplierForm(forms.ModelForm):
    """Form to add a renovation supplier or contractor."""

    template_name = "core/forms/supplier_form.html"

    class Meta:
        model = Supplier
        fields = ["name", "vat_number", "iban", "notes"]
        widgets = {
            "name": forms.TextInput(
                attrs={
                    "class": "input input-bordered w-full",
                    "placeholder": "Es. Edilizia Rossi Srl",
                }
            ),
            "vat_number": forms.TextInput(
                attrs={
                    "class": "input input-bordered w-full tabular-nums",
                    "placeholder": "Es. 12345678901",
                }
            ),
            "iban": forms.TextInput(
                attrs={
                    "class": "input input-bordered w-full font-mono text-sm",
                    "placeholder": "IT...",
                }
            ),
            "notes": forms.Textarea(
                attrs={
                    "class": "textarea textarea-bordered w-full",
                    "rows": 2,
                    "placeholder": "Referente, telefono, email...",
                }
            ),
        }


class DeductionRateForm(forms.Form):
    """Form to configure an annual IRPEF deduction rate per category."""

    template_name = "core/forms/deduction_rate_form.html"

    year = forms.IntegerField(
        label="Anno",
        min_value=2000,
        max_value=2100,
        widget=forms.NumberInput(
            attrs={
                "class": "input input-bordered w-full tabular-nums",
                "placeholder": "2026",
            }
        ),
    )
    category = forms.ChoiceField(
        label="Categoria",
        choices=Expense.Category.choices,
        widget=forms.Select(attrs={"class": "select select-bordered w-full"}),
    )
    rate = forms.DecimalField(
        label="Aliquota (%)",
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        widget=forms.NumberInput(
            attrs={
                "class": "input input-bordered w-full tabular-nums",
                "step": "0.01",
                "min": "0",
                "max": "100",
                "placeholder": "50.00",
            }
        ),
    )


class ExpenseForm(forms.ModelForm):
    """Form to record a renovation or furniture invoice (and optional payment)."""

    template_name = "core/forms/expense_form.html"

    is_paid = forms.BooleanField(
        label='Fattura già pagata (deseleziona per registrarla come "Da pagare")',
        required=False,
        widget=forms.CheckboxInput(
            attrs={
                "class": "checkbox checkbox-primary checkbox-sm",
                "x-model": "isPaid",
            }
        ),
    )
    invoice_file = forms.FileField(
        label="Documento fattura",
        required=True,
        widget=forms.ClearableFileInput(
            attrs={
                "class": "file-input file-input-bordered w-full",
            }
        ),
    )
    receipt_file = forms.FileField(
        label="Ricevuta",
        required=False,
        widget=forms.ClearableFileInput(
            attrs={
                "class": "file-input file-input-bordered w-full",
            }
        ),
    )

    class Meta:
        model = Expense
        fields = [
            "title",
            "invoice_number",
            "supplier",
            "amount",
            "date",
            "category",
            "payment_date",
            "paid_by",
            "deducted_by",
            "payment_account",
            "notes",
        ]
        widgets = {
            "title": forms.TextInput(
                attrs={
                    "class": "input input-bordered w-full",
                    "placeholder": "Es. Impianto elettrico / Cucina",
                }
            ),
            "invoice_number": forms.TextInput(
                attrs={
                    "class": "input input-bordered w-full tabular-nums",
                    "placeholder": "Es. FT-2026-014",
                }
            ),
            "supplier": forms.Select(
                attrs={
                    "class": "select select-bordered w-full",
                }
            ),
            "amount": forms.NumberInput(
                attrs={
                    "class": "input input-bordered w-full tabular-nums",
                    "step": "0.01",
                    "min": "0.01",
                    "placeholder": "0.00",
                }
            ),
            "date": forms.DateInput(
                format="%Y-%m-%d",
                attrs={
                    "type": "date",
                    "class": "input input-bordered w-full tabular-nums",
                },
            ),
            "category": forms.Select(
                attrs={
                    "class": "select select-bordered w-full",
                }
            ),
            "payment_date": forms.DateInput(
                format="%Y-%m-%d",
                attrs={
                    "type": "date",
                    "class": "input input-bordered w-full tabular-nums",
                },
            ),
            "paid_by": forms.Select(
                attrs={
                    "class": "select select-bordered w-full",
                }
            ),
            "deducted_by": forms.Select(
                attrs={
                    "class": "select select-bordered w-full",
                }
            ),
            "payment_account": forms.Select(
                attrs={
                    "class": "select select-bordered w-full",
                }
            ),
            "notes": forms.Textarea(
                attrs={
                    "class": "textarea textarea-bordered w-full",
                    "rows": 2,
                    "placeholder": "Dettagli facoltativi",
                }
            ),
        }

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.fields["supplier"].empty_label = "— Nessun fornitore —"
        self.fields["supplier"].queryset = Supplier.objects.all()
        self.fields["paid_by"].label = "Pagato da"
        self.fields["paid_by"].empty_label = "Condivisa"
        self.fields["paid_by"].queryset = Person.objects.all()
        self.fields["deducted_by"].label = "Detratta da"
        self.fields["deducted_by"].empty_label = "Condivisa"
        self.fields["deducted_by"].queryset = Person.objects.all()
        self.fields["payment_account"].empty_label = "— Nessun conto specifico —"
        self.fields["payment_account"].queryset = Account.objects.all()

    def _has_existing_receipt(self) -> bool:
        return (
            self.instance.pk is not None
            and self.instance.documents.filter(category=Document.Category.BONIFICO).exists()
        )

    def clean(self) -> dict:
        cleaned = super().clean()
        if cleaned.get("is_paid"):
            if not cleaned.get("payment_date"):
                self.add_error("payment_date", "Inserisci la data di pagamento.")
            if not cleaned.get("receipt_file") and not self._has_existing_receipt():
                self.add_error("receipt_file", "Carica la ricevuta del bonifico parlante.")
        else:
            cleaned["payment_date"] = None
            cleaned["paid_by"] = None
            cleaned["payment_account"] = None
        return cleaned

    def save(self, commit: bool = True) -> Expense:
        instance = super().save(commit=False)
        ref_date = instance.payment_date or instance.date
        instance.deduction_rate = get_deduction_rate(instance.category, ref_date)
        if commit:
            instance.save()
        return instance


class ExpenseUpdateForm(ExpenseForm):
    """Form to edit an existing expense and optionally replace its attached documents."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.fields["invoice_file"].required = False


class ProjectSettingsForm(forms.ModelForm):
    """Form to update the renovation project title in settings."""

    class Meta:
        model = ProjectSettings
        fields = ["title"]
        widgets = {
            "title": forms.TextInput(
                attrs={
                    "class": "input input-bordered w-full",
                    "placeholder": "Es. Progetto Ristrutturazione",
                }
            )
        }


class GoogleSyncForm(forms.Form):
    """Form to configure Google Sheets one-way synchronization."""

    template_name = "core/forms/google_sync_form.html"

    spreadsheet_id = forms.CharField(
        label="ID o URL del foglio Google",
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": "input input-bordered w-full font-mono text-sm",
                "placeholder": "https://docs.google.com/spreadsheets/d/...",
            }
        ),
    )
    auto_sync = forms.BooleanField(
        label="Sincronizza automaticamente ad ogni modifica",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "checkbox checkbox-primary checkbox-sm"}),
    )
    credentials_file = forms.FileField(
        label="Credenziali JSON Google",
        required=False,
        widget=forms.ClearableFileInput(
            attrs={
                "class": "file-input file-input-bordered w-full",
                "accept": ".json,application/json",
            }
        ),
    )


class DeadlineForm(forms.ModelForm):
    """Form to record a renovation deadline."""

    template_name = "core/forms/deadline_form.html"

    class Meta:
        model = Deadline
        fields = ["title", "due_date", "category", "amount", "notes"]
        widgets = {
            "title": forms.TextInput(
                attrs={
                    "class": "input input-bordered w-full",
                    "placeholder": "Es. Saldo idraulico / Deposito CILA",
                }
            ),
            "due_date": forms.DateInput(
                format="%Y-%m-%d",
                attrs={
                    "type": "date",
                    "class": "input input-bordered w-full tabular-nums",
                },
            ),
            "category": forms.Select(
                attrs={
                    "class": "select select-bordered w-full",
                }
            ),
            "amount": forms.NumberInput(
                attrs={
                    "class": "input input-bordered w-full tabular-nums",
                    "step": "0.01",
                    "min": "0.01",
                    "placeholder": "Facoltativo",
                }
            ),
            "notes": forms.Textarea(
                attrs={
                    "class": "textarea textarea-bordered w-full",
                    "rows": 2,
                    "placeholder": "Note facoltative",
                }
            ),
        }


NON_EXPENSE_DOCUMENT_CATEGORIES = [
    (value, label)
    for value, label in Document.Category.choices
    if value not in {Document.Category.FATTURA, Document.Category.BONIFICO}
]


class DocumentForm(forms.ModelForm):
    """Form to upload and categorize non-expense renovation documents."""

    template_name = "core/forms/document_form.html"

    class Meta:
        model = Document
        fields = ["title", "category", "document_date", "file", "notes"]
        widgets = {
            "title": forms.TextInput(
                attrs={
                    "class": "input input-bordered w-full",
                    "placeholder": "Es. Preventivo Impresa Edile / CILA",
                }
            ),
            "category": forms.Select(
                attrs={
                    "class": "select select-bordered w-full",
                    "x-model": "category",
                }
            ),
            "document_date": forms.DateInput(
                format="%Y-%m-%d",
                attrs={
                    "type": "date",
                    "class": "input input-bordered w-full tabular-nums",
                },
            ),
            "file": forms.ClearableFileInput(
                attrs={
                    "class": "file-input file-input-bordered w-full",
                }
            ),
            "notes": forms.Textarea(
                attrs={
                    "class": "textarea textarea-bordered w-full",
                    "rows": 2,
                    "placeholder": "Note facoltative (numero protocollo, riferimento, ecc.)",
                }
            ),
        }

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.fields["category"].choices = NON_EXPENSE_DOCUMENT_CATEGORIES
        self.initial.setdefault("category", Document.Category.PREVENTIVO)
