"""Internal API data must not enter shared browser or proxy caches."""


class PrivateApiResponsesMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path.startswith("/api/"):
            response["Cache-Control"] = "private, no-store"
            if response.get("Content-Type") == "text/event-stream":
                # The website would compress it, and to do that hold an answer back until it is complete.
                response["Cache-Control"] += ", no-transform"
        return response
