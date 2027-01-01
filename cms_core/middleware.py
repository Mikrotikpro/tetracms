from . import content, reach, services, speed, state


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
            response = speed.answer(request, self.get_response)
            if response.status_code == 404:
                response = content.after_404(request, response)
        return reach.keep_address(request, response)
