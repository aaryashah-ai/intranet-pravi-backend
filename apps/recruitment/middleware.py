from django.core.files.uploadhandler import FileUploadHandler, StopUpload
from django.http import JsonResponse

MAX_REQUEST_BYTES = 6 * 1024 * 1024
MAX_LEAVE_REQUEST_BYTES = 26 * 1024 * 1024  # Five documents, and the request itself.
MAX_ZIP_REQUEST = 26 * 1024 * 1024  # A ZIP of 25 MB and the list of people.


class BoundedUpload(FileUploadHandler):
    def __init__(self, request, limit=5 * 1024 * 1024):
        super().__init__(request)
        self.limit = limit
        self.received = 0
        self.files = 0

    def new_file(self, *args, **kwargs):
        super().new_file(*args, **kwargs)
        self.files += 1
        if self.files > 1:
            raise StopUpload(connection_reset=True)

    def receive_data_chunk(self, raw_data, start):
        self.received += len(raw_data)
        if self.received > self.limit:
            raise StopUpload(connection_reset=True)
        return raw_data

    def file_complete(self, file_size):
        return None


class IntakeProtectionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == 'POST' and request.path == '/api/v1/recruitment/imports/':
            try:
                length = int(request.META.get('CONTENT_LENGTH') or 0)
            except ValueError:
                return JsonResponse({'detail': 'Invalid request length'}, status=400)
            if length < 0 or length > 3 * 1024 * 1024:
                return JsonResponse({'detail': 'Import request exceeds 3 MiB'}, status=413)
            request.upload_handlers.insert(0, BoundedUpload(request))
        if request.method == 'POST' and request.path.startswith('/api/v1/recruitment/resume-zips/'):
            length = request.META.get('CONTENT_LENGTH') or ''
            if not length.isdigit():
                return JsonResponse({'detail': 'Invalid request length'}, status=400)
            if int(length) > MAX_ZIP_REQUEST:
                return JsonResponse({'detail': 'The ZIP file must be smaller than 25 MB'}, status=413)
            request.upload_handlers.insert(0, BoundedUpload(request, MAX_ZIP_REQUEST))
        if (request.method == 'POST' and request.path.startswith('/api/v1/careers/jobs/')
                and request.path.endswith('/apply/')):
            from apps.recruitment.services.protection import rate_limit
            from ninja.errors import HttpError
            try:
                rate_limit(request)
            except HttpError as exc:
                response = JsonResponse({'detail': exc.message}, status=exc.status_code)
                response['Retry-After'] = '60'
                return response
            try:
                length = int(request.META.get('CONTENT_LENGTH') or 0)
            except ValueError:
                return JsonResponse({'detail': 'Invalid request length'}, status=400)
            if length < 0 or length > MAX_REQUEST_BYTES:
                return JsonResponse({'detail': 'Application upload exceeds 6 MB'}, status=413)
            request.upload_handlers.insert(0, BoundedUpload(request))
        if request.method == 'POST' and request.path.startswith(('/api/v1/my-onboarding/', '/api/v1/my-documents/')):
            length = request.META.get('CONTENT_LENGTH') or ''
            if not length.isdigit():
                return JsonResponse({'detail': 'Invalid request length'}, status=400)
            if int(length) > MAX_REQUEST_BYTES:
                return JsonResponse({'detail': 'A document must be smaller than 5 MB'}, status=413)
            request.upload_handlers.insert(0, BoundedUpload(request, MAX_REQUEST_BYTES))
        if request.method == 'POST' and request.path == '/api/v1/hrms/leave/requests/with-documents':
            try:
                length = int(request.META.get('CONTENT_LENGTH') or 0)
            except ValueError:
                return JsonResponse({'detail': 'Invalid request length'}, status=400)
            if length < 0 or length > MAX_LEAVE_REQUEST_BYTES:
                return JsonResponse({'detail': 'The documents are too large. Send five of 5 MB each at most'}, status=413)
            # No BoundedUpload: it stops reading, and the files before that would be sent without the others.
            # The leave service refuses the whole request when one file is too large.
        return self.get_response(request)
