from django.contrib.admin.apps import AdminConfig


class PanelConfig(AdminConfig):
    default_site = "cms_core.base.panel.PanelSite"
