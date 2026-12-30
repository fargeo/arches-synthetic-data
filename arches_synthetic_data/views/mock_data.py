import json
import os
import tempfile

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.generic import View

from arches.app.utils.permission_backend import group_required
from arches.app.utils.response import JSONErrorResponse, JSONResponse
from arches.app.views.api import APIBase

from arches_synthetic_data.utils.configuration import (
    ConfigurationError,
    get_configuration_document,
    load_saved_counts,
    parse_configuration_document,
    reset_counts,
    save_counts,
)
from arches_synthetic_data.utils.duckdb_io import (
    MockDataFileError,
    export_mock_data,
    import_mock_data,
)
from arches_synthetic_data.utils.introspection import load_resource_models

PERMITTED_GROUPS = ("Application Administrator",)
DUCKDB_CONTENT_TYPE = "application/vnd.duckdb"
UPLOAD_FIELD = "file"


def user_can_manage_mock_data(user) -> bool:
    return group_required(user, *PERMITTED_GROUPS)


class MockDataPermissionMixin:
    def dispatch(self, request, *args, **kwargs):
        if not user_can_manage_mock_data(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


def _timestamped_filename(extension: str) -> str:
    return f"arches-synthetic-data-{timezone.now():%Y%m%d-%H%M%S}.{extension}"


@method_decorator(ensure_csrf_cookie, name="dispatch")
class MockDataManagerView(View):
    template_name = "views/mock-data-manager.htm"

    def get(self, request):
        if not request.user.is_authenticated or request.user.username == "anonymous":
            return redirect_to_login(request.get_full_path(), reverse("auth"))
        if not user_can_manage_mock_data(request.user):
            raise PermissionDenied
        return render(
            request,
            self.template_name,
            {"main_script": "views/mock-data-manager", "page_title": _("Mock Data")},
        )


class MockDataConfigurationAPI(MockDataPermissionMixin, APIBase):
    def get(self, request):
        return JSONResponse(get_configuration_document(include_nodes=True))

    def put(self, request):
        try:
            document = json.loads(request.body)
            counts = parse_configuration_document(document, load_resource_models())
        except json.JSONDecodeError:
            return JSONErrorResponse(
                _("Invalid request"),
                _("The request body is not valid JSON."),
                status=400,
            )
        except ConfigurationError as error:
            return JSONErrorResponse(
                _("Invalid configuration"), error.errors, status=400
            )
        save_counts(counts)
        return JSONResponse(get_configuration_document(include_nodes=True))

    def delete(self, request):
        reset_counts()
        return JSONResponse(get_configuration_document(include_nodes=True))


class MockDataConfigurationExportAPI(MockDataPermissionMixin, APIBase):
    def get(self, request):
        document = get_configuration_document()
        response = HttpResponse(
            json.dumps(document, indent=2), content_type="application/json"
        )
        response["Content-Disposition"] = (
            f'attachment; filename="{_timestamped_filename("json")}"'
        )
        return response


class MockDataExportAPI(MockDataPermissionMixin, APIBase):
    """Generate mock data from the saved configuration and download it as a
    DuckDB file. An optional integer ``seed`` makes the output repeatable."""

    def get(self, request):
        seed = request.GET.get("seed") or None
        if seed is not None:
            try:
                seed = int(seed)
            except ValueError:
                return JSONErrorResponse(
                    _("Invalid seed"), _("The seed must be a whole number."), status=400
                )

        directory = tempfile.mkdtemp(prefix="arches-synthetic-data-")
        path = os.path.join(directory, "mock-data.duckdb")
        export_mock_data(path, load_resource_models(), load_saved_counts(), seed=seed)
        return FileResponse(
            _DeletingFile(path, directory),
            as_attachment=True,
            filename=_timestamped_filename("duckdb"),
            content_type=DUCKDB_CONTENT_TYPE,
        )


class MockDataImportAPI(MockDataPermissionMixin, APIBase):
    def post(self, request):
        upload = request.FILES.get(UPLOAD_FIELD)
        if upload is None:
            return JSONErrorResponse(
                _("No file"), _("Choose a DuckDB file to import."), status=400
            )
        with tempfile.TemporaryDirectory(prefix="arches-synthetic-data-") as directory:
            path = os.path.join(directory, "upload.duckdb")
            with open(path, "wb") as destination:
                for chunk in upload.chunks():
                    destination.write(chunk)
            try:
                summary = import_mock_data(path, user=request.user)
            except MockDataFileError as error:
                return JSONErrorResponse(_("Import failed"), error.errors, status=400)
        return JSONResponse(summary.as_dict())


class _DeletingFile:
    """A file object that removes its file and directory when closed, so
    the exported DuckDB file does not outlive the response."""

    def __init__(self, path: str, directory: str):
        self._file = open(path, "rb")
        self._path = path
        # FileResponse reads the size from the path to set Content-Length.
        self.name = path
        self._directory = directory

    def read(self, *args):
        return self._file.read(*args)

    def close(self):
        self._file.close()
        if os.path.exists(self._path):
            os.remove(self._path)
        if os.path.isdir(self._directory):
            os.rmdir(self._directory)
