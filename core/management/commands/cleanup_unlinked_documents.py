from django.core.management.base import BaseCommand

from core.models import Document


class Command(BaseCommand):
    """Delete invoice and transfer receipt documents not linked to any expense."""

    help = "Delete unlinked invoice (fattura) and transfer receipt (bonifico) documents."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--dry_run",
            "--dry-run",
            action="store_true",
            dest="dry_run",
            help="Preview documents to delete without removing records or files.",
        )

    def handle(self, *args, **options) -> None:
        dry_run: bool = options["dry_run"]
        qs = Document.objects.filter(
            linked_expense__isnull=True,
            category__in=[Document.Category.FATTURA, Document.Category.BONIFICO],
        )
        docs = list(qs)

        if not docs:
            self.stdout.write("Nessun documento scollegato (fattura/bonifico) trovato.")
            return

        if dry_run:
            self.stdout.write(f"[DRY RUN] Verrebbero eliminati {len(docs)} documenti scollegati:")
            for doc in docs:
                self.stdout.write(f"  - [{doc.pk}] {doc.get_category_display()}: {doc.title}")
            return

        deleted_count = 0
        for doc in docs:
            doc.delete()
            deleted_count += 1

        self.stdout.write(self.style.SUCCESS(f"Eliminati {deleted_count} documenti scollegati."))
