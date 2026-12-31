import re
from html import unescape

from django import template
from django.core.exceptions import ValidationError
from django.template.defaultfilters import linebreaks
from django.utils.html import conditional_escape, format_html
from django.utils.safestring import mark_safe

from cms_core.base.templatetags.fa import fa
from cms_core import state
from cms_core.models import menu_address
from cms_core.texts import SLOT

register = template.Library()


@register.simple_tag
def text(key):
    """A text in a template that is rendered without the request, such as the one of a form field. Elsewhere: {{ t.key }}."""
    return state.current().texts[key]


@register.filter
def put(sentence, value):
    """'سلام {نام}' with the name in its place. Everything is escaped; whole numbers get Persian digits."""
    value = conditional_escape(fa(value) if isinstance(value, int) else value)
    return mark_safe(SLOT.sub(lambda _: value, conditional_escape(sentence)))


@register.filter
def put_ltr(sentence, value):
    return put(sentence, format_html('<bdi dir="ltr">{}</bdi>', value))


LINK = re.compile(r"\[([^\[\]]+)\]\(([^()\s]+)\)")


@register.filter
def with_links(text):
    """Paragraphs of plain text in which [words](address) becomes a link. Everything else is escaped."""
    def link(match):
        try:
            menu_address(unescape(match[2]))
        except ValidationError:
            return match[0]
        return f'<a href="{match[2]}" rel="noopener">{match[1]}</a>'

    return mark_safe(linebreaks(mark_safe(LINK.sub(link, conditional_escape(text))), autoescape=False))


@register.filter
def two_tone(name):
    """The site name as a logo: the last word has the second colour."""
    first, space, last = name.rpartition(" ")
    return format_html("{} <span>{}</span>", first, last) if space else name
