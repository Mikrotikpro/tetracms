"""A template engine for installed themes: templates from the package only, a fixed list of tags and filters, and no Python objects.

A package can only print the plain values that the core hands to it (see cms_core/themes.py): no model, request, setting or function.
The checks here run when a package is installed and again whenever it is loaded, so that a row changed behind the panel (a restored
backup) is checked too.
"""
import re
from types import MappingProxyType

from django.template import Context, Engine, TemplateDoesNotExist, TemplateSyntaxError
from django.template.base import Lexer, Origin, TokenType
from django.template.loaders.base import Loader

from django.template.defaulttags import ForNode
from django.template.loader_tags import ExtendsNode, IncludeNode
from django.utils.functional import Promise
from django.utils.safestring import SafeData

from . import library, output

LIBRARY = library.__name__
MAX_TEMPLATE = 100_000
MAX_DEPTH = 3  # loops inside loops
NAME = re.compile(r"[a-z0-9_][a-z0-9_./-]{0,80}\.html")
# What a page must never hold, whatever builds it. The content security policy stops scripts anyway; these do not need one.
FORBIDDEN = re.compile(r"<\s*(script|style|iframe|frame|object|embed|base|applet|portal|form|input|button|select|textarea|svg|math)\b|"
                       r"formaction|http-equiv|\son[a-z]+\s*=|javascript\s*:|data\s*:\s*text", re.I)
# This early look at the source gives a clear message; what decides is output.problem() on what comes out.
MAX_OUTPUT = 2_000_000

class ThemeError(Exception):
    """What a person reads about a theme that cannot be used."""

class FromDict(Loader):
    def __init__(self, engine, files):
        super().__init__(engine)
        self.files = files

    def get_template_sources(self, template_name):
        for index, templates in enumerate(self.files):
            if template_name in templates:
                yield Origin(name=f"{index}:{template_name}", template_name=template_name, loader=self)

    def get_contents(self, origin):
        index, name = origin.name.split(":", 1)
        try:
            return self.files[int(index)][name]
        except (KeyError, IndexError):
            raise TemplateDoesNotExist(origin)

    def get_template(self, template_name, skip=None):
        return library.metered(super().get_template(template_name, skip))

class ThemeEngine(Engine):
    default_builtins = [LIBRARY]

    def __init__(self, files):
        """files: templates of the theme, then those of its parent: {name: source}."""
        self.sources = files
        super().__init__(dirs=[], app_dirs=False, libraries={"static": LIBRARY, "fa": LIBRARY, "look": LIBRARY}, string_if_invalid="",
                         loaders=[(f"{__name__}.FromDict", files)])

def _words(source):
    """What a tag or variable names, without the words in quotes."""
    for token in Lexer(source).tokenize():
        if token.token_type in (TokenType.VAR, TokenType.BLOCK):
            text = re.sub(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", "''", token.contents)
            yield token.token_type, text

def check_source(name, source):
    """Refuses a template that is too big, holds markup that a theme may never write, or looks into the engine."""
    if not NAME.fullmatch(name) or ".." in name:
        raise ThemeError(f"نام فایل «{name}» مجاز نیست.")
    if len(source) > MAX_TEMPLATE:
        raise ThemeError(f"«{name}» خیلی بزرگ است.")
    if found := FORBIDDEN.search(source):
        raise ThemeError(f"«{name}»: «{found[0].strip()}» در قالب مجاز نیست. قالب نمی‌تواند کد اجرا کند.")
    for kind, words in _words(source):
        if kind == TokenType.BLOCK:
            parts = words.split(None, 1)
            if not parts or parts[0] in ("block", "endblock"):
                continue
            words = parts[1] if len(parts) > 1 else ""
        # `block` leads to the whole engine; only `block.super` is meant for templates.
        if re.search(r"(?<![\w.])block\b(?!\.super\b)", words) or re.search(r"(?:^|[\s|:=(])_|\._", words):
            raise ThemeError(f"«{name}»: دسترسی به «block» یا نام‌هایی که با _ شروع می‌شوند مجاز نیست.")

def _walk(nodes, depth=0):
    for node in nodes:
        if isinstance(node, (ExtendsNode, IncludeNode)):
            expression = node.parent_name if isinstance(node, ExtendsNode) else node.template
            if not isinstance(expression.var, str):
                raise ThemeError("نام فایل در extends و include باید نوشته شود، نه متغیر.")
        here = depth + isinstance(node, ForNode)
        if here > MAX_DEPTH:
            raise ThemeError("حلقه‌های تودرتو بیش از حد است.")
        for attribute in node.child_nodelists:
            _walk(getattr(node, attribute, []), here)

def make(files):
    """The engine of these templates, after every one is checked and compiled."""
    for templates in files:
        for name, source in templates.items():
            check_source(name, source)
    engine = ThemeEngine(files)
    for templates in files:
        for name in templates:
            try:
                _walk(engine.get_template(name).nodelist)
            except (TemplateSyntaxError, TemplateDoesNotExist) as error:
                raise ThemeError(f"«{name}»: {error}") from None
    return engine

def plain(value):
    """A copy of plain data that a template cannot change and cannot leave: text, numbers, dates, tuples and read-only mappings."""
    if isinstance(value, (Promise, SafeData, str)) or value is None or isinstance(value, (bool, int, float)) or hasattr(value, "isoformat"):
        return value
    if isinstance(value, dict):
        return MappingProxyType({str(key): plain(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(plain(item) for item in value)
    raise ThemeError(f"a theme may not be given a {type(value).__name__}")

def render(engine, name, data, static):
    """The page `name` of a theme with these values. `static(path)` answers {% static %}."""
    token = library.start()
    try:
        context = Context({**{key: plain(value) for key, value in data.items()}, "theme_static": static}, autoescape=True)
        out = engine.get_template(name).render(context)
        library.on_time()
    finally:
        library.budget.reset(token)
    if len(out) > MAX_OUTPUT:
        raise ThemeError("خروجی قالب خیلی بزرگ است.")
    if wrong := output.problem(out):
        raise ThemeError(f"در خروجی قالب مجاز نیست: {wrong}")
    return out
