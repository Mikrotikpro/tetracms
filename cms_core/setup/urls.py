from django.urls import path

from . import views

urlpatterns = [
    path("", views.unlock, name="setup_unlock"),
    path("setup.css", views.style, name="setup_style"),
    path("finish/", views.finish, name="setup_finish"),
    path("<slug:name>/", views.step, name="setup_step"),
]
