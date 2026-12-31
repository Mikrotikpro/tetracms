from .areas import AREAS

urlpatterns = [url for area in AREAS for url in area.public_urls()]
