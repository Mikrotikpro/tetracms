"""Every tag and filter that a template of an installed theme may use. Nothing else exists there; `load` only finds these.

What is left out, and why: `safe`, `autoescape` and `debug` (they open the door to markup and data), `url` of the panel (it would tell
the secret address), and filters and tags that can make a short template ask for gigabytes (`center`, `ljust`, `rjust`, `stringformat`,
`floatformat`, `add`, `join`, `widthratio`, `filter`, `lorem`).
"""
import time
from contextvars import ContextVar
from functools import wraps

from django.template import Library, TemplateSyntaxError, defaultfilters, defaulttags, loader_tags
from django.urls import reverse
from django.utils.html import conditional_escape

from cms_core.base.templatetags.fa import card, fa, gold, jalali, toman
from cms_core.templatetags.look import SLOT, put, two_tone

register = Library()
LOOPS = 10_000  # turns of all loops of one page together
# What one page may cost, counted while it is made: turns of loops, nodes rendered, characters made by them (at every level).
NODES, CHARS, PUT = 300_000, 20_000_000, 20_000
# Work that writes no text (a filter inside an if, say) is not seen by the counts above, so a page also has a time: processor time
# of this thread, so that a busy server does not count against a theme. An ordinary page takes a few milliseconds.
SECONDS = 3
FORMAT = 40  # the longest format of a date: Django reads it letter by letter
budget = ContextVar("theme_budget", default=None)  # [turns of loops, nodes, characters, the time at which the page must be done]


def start():
    """The budget of one page."""
    return budget.set([0, 0, 0, time.thread_time() + SECONDS])


def on_time():
    spent = budget.get()
    if spent is not None and time.thread_time() > spent[3]:
        raise RuntimeError("the theme asks for too much time")


# The public pages a theme may link to, by the name of their address.
ADDRESSES = {"home", "blog", "blog_category", "account", "login", "register"}

def _short(form):
    if form is not None and len(str(form)) > FORMAT:
        raise RuntimeError("the theme asks for too much: the format of a date is too long")


@register.tag("now")
def short_now(parser, token):
    node = defaulttags.now(parser, token)
    if len(node.format_string) > FORMAT:
        raise TemplateSyntaxError(f"the format of now is longer than {FORMAT}")
    return node


@register.filter(name="date", expects_localtime=True, is_safe=False)
def short_date(value, form=None):
    _short(form)
    return defaultfilters.date(value, form)


@register.filter(name="time", expects_localtime=True, is_safe=False)
def short_time(value, form=None):
    _short(form)
    return defaultfilters.time(value, form)


for name in "comment cycle firstof if ifchanged regroup spaceless templatetag verbatim with load".split():
    register.tags[name] = defaulttags.register.tags[name]
for name in ("block", "include"):
    register.tags[name] = loader_tags.register.tags[name]
for name in ("default default_if_none length lower upper title capfirst truncatechars truncatewords linebreaks linebreaksbr "
             "escape urlencode first last slice yesno pluralize divisibleby striptags").split():
    register.filters[name] = defaultfilters.register.filters[name]
for function in (fa, toman, card, jalali, two_tone):
    register.filters[function.__name__] = function


def _counted(render):
    def run(context):
        spent = budget.get()
        if spent is None:
            return render(context)
        on_time()
        spent[1] += 1
        if spent[1] > NODES:
            raise RuntimeError("the theme asks for too much work")
        out = render(context)
        on_time()  # again: {% if %} takes the error of a filter for "false" and goes on
        spent[2] += len(out)
        if spent[2] > CHARS:
            raise RuntimeError("the theme asks for too much text")
        return out
    return run


def metered(template):
    """The template with every node counted, so that include, block.super and loops stop while they run, not after."""
    waiting = list(template.nodelist)
    while waiting:
        node = waiting.pop()
        if "render_annotated" not in vars(node):
            node.render_annotated = _counted(node.render_annotated)
            for name in node.child_nodelists:
                waiting.extend(getattr(node, name, []))
    return template


class CountedExtends(loader_tags.ExtendsNode):
    def find_template(self, template_name, context):  # it makes the parent without the loader's get_template
        return metered(super().find_template(template_name, context))


@register.tag("extends")
def counted_extends(parser, token):
    node = loader_tags.do_extends(parser, token)
    node.__class__ = CountedExtends
    return node


@register.filter(name="put")
def short_put(sentence, value):
    """{{ t.x|put:name }}. A sentence with many places and a long value would grow without end."""
    size = len(str(sentence)) + len(SLOT.findall(str(sentence))) * len(conditional_escape(value))
    if size > PUT:
        raise RuntimeError("the theme asks for too much text")
    return put(sentence, value)


@register.filter(name="gold")
def gold_words(value, tag="span"):
    return gold(value, tag if tag in ("span", "b") else "span")


class LimitedFor(defaulttags.ForNode):
    def render(self, context):
        spent = budget.get()
        if spent is not None:
            values = self.sequence.resolve(context)
            spent[0] += len(values) if hasattr(values, "__len__") else 0
            if spent[0] > LOOPS:
                raise RuntimeError("the theme asks for too many turns of its loops")
        return super().render(context)


@register.tag("for")
def limited_for(parser, token):
    node = defaulttags.do_for(parser, token)
    node.__class__ = LimitedFor
    return node


@register.simple_tag
def url(name, *args):
    """{% url 'blog' %}: only addresses of the public site."""
    if name not in ADDRESSES:
        raise TemplateSyntaxError(f"a theme may not ask for the address {name!r}")
    return reverse(name, args=args)


@register.simple_tag(takes_context=True)
def static(context, path):
    """{% static 'css/a.css' %}: a file of the theme, else one of the site."""
    return context.get("theme_static")(path)


def _timed(function):
    @wraps(function)  # keeps what Django reads from a filter: is_safe, needs_autoescape, the arguments
    def run(*args, **kwargs):
        on_time()
        return function(*args, **kwargs)
    return run


# Every filter looks at the clock: one {% if %} may call thousands of them before its node ends.
register.filters = {name: _timed(function) for name, function in register.filters.items()}
