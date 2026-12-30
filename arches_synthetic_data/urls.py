from django.conf import settings
from django.conf.urls.static import static
from django.conf.urls.i18n import i18n_patterns
from django.urls import include, path

from arches_synthetic_data.views.mock_data import (
    MockDataConfigurationAPI,
    MockDataConfigurationExportAPI,
    MockDataExportAPI,
    MockDataImportAPI,
    MockDataManagerView,
)

urlpatterns = [
    path("mock-data", MockDataManagerView.as_view(), name="mock_data_manager"),
    path(
        "api/mock-data/configuration",
        MockDataConfigurationAPI.as_view(),
        name="mock_data_configuration",
    ),
    path(
        "api/mock-data/configuration/export",
        MockDataConfigurationExportAPI.as_view(),
        name="mock_data_configuration_export",
    ),
    path(
        "api/mock-data/export",
        MockDataExportAPI.as_view(),
        name="mock_data_export",
    ),
    path(
        "api/mock-data/import",
        MockDataImportAPI.as_view(),
        name="mock_data_import",
    ),
]

handler400 = "arches.app.views.main.custom_400"
handler403 = "arches.app.views.main.custom_403"
handler404 = "arches.app.views.main.custom_404"
handler500 = "arches.app.views.main.custom_500"

# Ensure Arches core urls are superseded by project-level urls
# Bundled applications enabled in INSTALLED_APPS still need their routes
# mounted. Drop any you removed from INSTALLED_APPS.
urlpatterns.append(path("", include("arches.extensions.querysets.urls")))
urlpatterns.append(path("", include("arches.extensions.vue_components.urls")))
urlpatterns.append(path("", include("arches.extensions.controlled_lists.urls")))

urlpatterns.append(path("", include("arches.urls")))

# Adds URL pattern to serve media files during development
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# Only handle i18n routing in active project. This will still handle the routes provided by Arches core and Arches applications,
# but handling i18n routes in multiple places causes application errors.
if settings.ROOT_URLCONF == __name__:
    if settings.SHOW_LANGUAGE_SWITCH is True:
        urlpatterns = i18n_patterns(*urlpatterns)

    urlpatterns.append(path("i18n/", include("django.conf.urls.i18n")))
