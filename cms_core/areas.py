"""The six areas of the core in the panel. Every area module has these functions, even when they do nothing:

ready()                   once at start, after all models and after django.contrib.auth: connect signal receivers here
panel_urls(admin_site)    paths under the panel, each view wrapped in admin_site.admin_view and named <area>_<something>
public_urls()             paths of the public site; they are looked up before the articles, which take any single word
tiles(request)            boxes of the dashboard: [{"title": "۳", "text": "...", "url": "...", "hot": True}], only what this user may see
menu(request)             more items for the panel menu: [{"group": "تنظیمات", "title": "بکاپ", "url": "..."}], only what this user may open;
                          a group is named as in own.py or «حساب من», a new name makes a new group. "count" is optional.
                          Models get their item by themselves

What a part of the site adds has the same form, see registry.py: panel_urls, urls, tile, panel_items.
"""
from . import backup, content, look, reach, security, services

AREAS = (look, backup, services, reach, security, content)
