from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from core import views

urlpatterns = [
    path("", views.home, name="home"),
    path("scadenze/", views.deadlines_view, name="deadlines"),
    path("scadenze/aggiungi/", views.deadline_create, name="deadline_create"),
    path("scadenze/<int:pk>/stato/", views.deadline_toggle, name="deadline_toggle"),
    path("scadenze/<int:pk>/elimina/", views.deadline_delete, name="deadline_delete"),
    path("documenti/", views.documents_view, name="documents"),
    path("documenti/aggiungi/", views.document_create, name="document_create"),
    path("documenti/<int:pk>/paga/", views.document_pay, name="document_pay"),
    path("documenti/<int:pk>/elimina/", views.document_delete, name="document_delete"),
    path("spese/", views.expenses_view, name="expenses"),
    path("spese/aggiungi/", views.expense_create, name="expense_create"),
    path("spese/<int:pk>/modifica/", views.expense_update, name="expense_update"),
    path("spese/<int:pk>/paga/", views.expense_mark_paid, name="expense_mark_paid"),
    path("spese/<int:pk>/elimina/", views.expense_delete, name="expense_delete"),
    path("impostazioni/", views.settings_view, name="settings_page"),
    path("impostazioni/progetto/salva/", views.project_settings_save, name="project_settings_save"),
    path("impostazioni/persone/aggiungi/", views.person_create, name="person_create"),
    path("impostazioni/persone/<int:pk>/elimina/", views.person_delete, name="person_delete"),
    path("impostazioni/conti/aggiungi/", views.account_create, name="account_create"),
    path("impostazioni/conti/<int:pk>/modifica/", views.account_update, name="account_update"),
    path("impostazioni/conti/<int:pk>/elimina/", views.account_delete, name="account_delete"),
    path("impostazioni/fornitori/aggiungi/", views.supplier_create, name="supplier_create"),
    path("impostazioni/fornitori/<int:pk>/elimina/", views.supplier_delete, name="supplier_delete"),
    path("impostazioni/aliquote/salva/", views.deduction_rate_save, name="deduction_rate_save"),
    path(
        "impostazioni/aliquote/<int:pk>/elimina/",
        views.deduction_rate_delete,
        name="deduction_rate_delete",
    ),
    path("impostazioni/google-sync/salva/", views.google_sync_save, name="google_sync_save"),
    path("impostazioni/google-sync/esegui/", views.google_sync_now, name="google_sync_now"),
    path("impostazioni/google-sync/importa/", views.google_import_now, name="google_import_now"),
    path("google-sync/stato/", views.google_sync_status, name="google_sync_status"),
    path("google-sync/riprova/", views.google_sync_flush, name="google_sync_flush"),
    path("aggiornamenti/controlla/", views.update_check, name="update_check"),
    path("aggiornamenti/applica/", views.update_apply, name="update_apply"),
    path("accounts/", include("django.contrib.auth.urls")),
    path(
        ".well-known/change-password",
        RedirectView.as_view(pattern_name="password_change"),
    ),
    path("admin/", admin.site.urls),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
