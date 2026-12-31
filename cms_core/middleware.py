from . import content, reach, services, state


class CmsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = state.start()
        try:
            return self.process(request)
        finally:
            state.stop(token)

    def process(self, request):
        response = services.maintenance_response(request)
        if response is None:
            response = self.get_response(request)
            if response.status_code == 404:
                response = content.after_404(request, response)
        return reach.keep_address(request, response)
