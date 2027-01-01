"""The assistant for search engines and AI search: what a text needs, told from the text itself. Nothing is sent anywhere.

This file only reads and judges; seo_panel.py shows it in the panel. The only public effect is faq_ld(): FAQPage data of an article,
made from the questions and answers that the article shows.
"""
import re
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urlsplit

from django.conf import settings

from cms_core import features
from cms_core.base import seo
from cms_core.base.templatetags.fa import fa

SEO, READ, AI = "سئو", "خوانایی", "جستجوی هوش مصنوعی"
GROUPS = (SEO, READ, AI)

# ---------- Persian text

_LETTERS = str.maketrans({"ي": "ی", "ى": "ی", "ك": "ک", "ة": "ه", "ۀ": "ه", "أ": "ا", "إ": "ا", "ؤ": "و",
                          **{chr(0x06F0 + n): str(n) for n in range(10)}, **{chr(0x0660 + n): str(n) for n in range(10)}})
_MARKS = re.compile("[\u064b-\u065f\u0670\u0640\u200d\u200e\u200f\u2066-\u2069]")


def normalize(text, zwnj=" "):
    """One spelling: Arabic letters and digits, vowel marks, and the half space (kept as a space, or removed)."""
    text = unicodedata.normalize("NFKC", str(text or "")).translate(_LETTERS)
    return " ".join(_MARKS.sub("", text).replace("\u200c", zwnj).lower().split())


def matcher(words):
    """A test of a text: whether the words stand in it, however the half space was typed in either."""
    wanted = {normalize(words, zwnj) for zwnj in (" ", "")} - {""}

    def stands_in(text):
        found = [normalize(text, zwnj) for zwnj in (" ", "")]
        return any(part in whole for part in wanted for whole in found)

    return stands_in


def contains(text, words):
    return matcher(words)(text)


def same(text):
    """What two titles or keywords are compared by."""
    return normalize(text, "").replace(" ", "")


# ---------- the text as a list of pieces

# Reading a text must stay cheap whatever is in it: visitors pay for it on each view of an article.
MOST_HTML = 200_000  # characters that are read; an article with more gets no FAQ data
MOST_DEPTH = 100  # blocks inside blocks

_BLOCKS = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th", "pre", "blockquote", "figcaption", "div", "figure", "table", "ul", "ol", "tr"}

_KINDS = {"h1", "h2", "h3", "h4", "h5", "h6", "li", "td", "th", "pre", "p"}


@dataclass
class Text:
    pieces: list = field(default_factory=list)  # [kind, text, class]: "h2", "p", "li", ... in the order of the page
    links: list = field(default_factory=list)  # [href, words]
    images: list = field(default_factory=list)  # alt of each
    lists: int = 0
    tables: int = 0
    headed_tables: int = 0
    deep: bool = False  # nested further than is followed

    def words(self):
        return [word for _, text, _ in self.pieces for word in text.split()]

    def headings(self):
        return [(int(kind[1]), text) for kind, text, _ in self.pieces if re.fullmatch("h[1-6]", kind)]

    def paragraphs(self):
        return [text for kind, text, _ in self.pieces if kind == "p"]


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found, self.stack, self.buffer, self.link, self.headed = Text(), [], [], None, False

    def flush(self):
        text = " ".join("".join(self.buffer).split())
        self.buffer = []
        if text:
            kind, css = self.stack[-1][1:] if self.stack else ("p", "")
            self.found.pieces.append([kind, text, css])

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in _BLOCKS:
            self.flush()
            if len(self.stack) >= MOST_DEPTH:
                self.found.deep = True
            else:  # with what a text here is: worked out once, not for each piece
                outer = self.stack[-1][1:] if self.stack else ("p", "")
                self.stack.append((tag, *((tag, attrs.get("class") or "") if tag in _KINDS else outer)))
        if tag == "br":
            self.buffer.append(" ")
        elif tag == "a" and attrs.get("href"):
            self.link = [attrs["href"].strip(), ""]
            self.found.links.append(self.link)
        elif tag == "img":
            alt = (attrs.get("alt") or "").strip()
            self.found.images.append(alt)
            if self.link:
                self.link[1] += alt
        elif tag in ("ul", "ol"):
            self.found.lists += 1
        elif tag == "table":
            self.found.tables += 1
            self.headed = False
        elif tag == "th" and not self.headed:
            self.headed = True
            self.found.headed_tables += 1

    def handle_endtag(self, tag):
        if tag == "a":
            self.link = None
        if tag in _BLOCKS:
            self.flush()
            for at in range(len(self.stack) - 1, -1, -1):
                if self.stack[at][0] == tag:
                    del self.stack[at:]
                    break

    def handle_data(self, data):
        self.buffer.append(data)
        if self.link:
            self.link[1] += data


def read(html, filled=False):
    """filled: a page, whose {word} places the site fills in. An article shows them as they are written."""
    reader = _Reader()
    html = (html or "")[:MOST_HTML]
    reader.feed(re.sub(r"\{\w+\}", "", html) if filled else html)
    reader.close()
    reader.flush()
    return reader.found


def _is_question(text, css):
    return "qa" in css.split() or text.rstrip().endswith(("؟", "?"))


def questions(text):
    """[(question, answer)]: each heading that asks, with what the page shows under it, up to the next heading."""
    pairs, open_ = [], None
    for kind, words, css in text.pieces:
        if re.fullmatch("h[1-6]", kind):
            open_ = [words, []] if _is_question(words, css) else None
            if open_:
                pairs.append(open_)
        elif open_:
            open_[1].append(words)
    return [(question, " ".join(answer)) for question, answer in pairs if answer]


def faq_ld(item):
    """FAQPage data of an article, or None: while the assistant is off, or when the article answers no question."""
    if not features.on(features.SEO) or len(item.body) > MOST_HTML:  # the switch first: off reads no text
        return None
    text = read(item.body)
    pairs = [] if text.deep else questions(text)
    return {"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                                               for q, a in pairs]} if pairs else None


# ---------- the score

@dataclass
class Draft:
    """What is judged: the fields of the form, or of a stored article or page."""

    article: bool
    title: str = ""
    seo_title: str = ""
    seo_description: str = ""
    focus_keyword: str = ""
    noindex: bool = False
    slug: str = ""
    summary: str = ""
    html: str = ""
    image: bool = False  # a main picture that the page shows
    image_alt: str = ""
    faq: list = field(default_factory=list)  # [(question, answer)] shown outside the text (ready-made parts of a page)


@dataclass
class Check:
    group: str
    ok: bool
    weight: int
    text: str  # what is good, or what to do


VAGUE = {same(words) for words in ("اینجا", "اینجا کلیک کنید", "کلیک کنید", "کلیک", "لینک", "این لینک", "بیشتر", "ادامه", "ادامه مطلب", "here", "click here")}


def _internal(href):
    if href.startswith("/"):
        return not href.startswith("//")
    return urlsplit(href).netloc == urlsplit(settings.SITE_URL).netloc and href.startswith(("http:", "https:"))


def _outbound(href):
    return href.startswith(("http://", "https://", "//")) and not _internal(href)


def analyze(draft, other_titles=(), other_keywords=()):
    """other_titles, other_keywords: what other articles and pages already use, as same() of each, with the words for the message."""
    text, checks = read(draft.html, filled=not draft.article), []

    def check(group, ok, weight, good, todo):
        checks.append(Check(group, bool(ok), weight, good if ok else todo))

    words = len(text.words())
    title = draft.seo_title or draft.title
    brand = seo.brand()
    full_title = f"{title} | {brand}" if brand else title
    paragraphs = text.paragraphs()
    opening = [draft.summary] if draft.summary else []
    first_heading = next((at for at, piece in enumerate(text.pieces) if re.fullmatch("h[1-6]", piece[0])), len(text.pieces))
    opening += [piece[1] for piece in text.pieces[:first_heading] if piece[0] == "p"][:1]
    headings = text.headings()
    key = draft.focus_keyword.strip()
    has_key = matcher(key)

    # ---------- search engines
    if not key:
        check(SEO, False, 24, "", "کلمهٔ کلیدی اصلی را بنویسید تا بقیهٔ موردها سنجیده شود.")
    else:
        check(SEO, True, 4, "کلمهٔ کلیدی اصلی نوشته شده است.", "")
        check(SEO, has_key(title), 8, "کلمهٔ کلیدی در عنوان هست.", "کلمهٔ کلیدی را در عنوان بیاورید.")
        check(SEO, has_key(draft.seo_description), 4, "کلمهٔ کلیدی در توضیح متا هست.", "کلمهٔ کلیدی را در «توضیح متا» بیاورید.")
        start = " ".join([draft.summary, *paragraphs[:1]]) or " ".join(text.words()[:80])
        check(SEO, has_key(start), 5, "کلمهٔ کلیدی در شروع متن هست.", "کلمهٔ کلیدی را در پاراگراف اول بیاورید.")
        check(SEO, any(has_key(words_) for _, words_ in headings), 4,
              "کلمهٔ کلیدی در یک تیتر هست.", "کلمهٔ کلیدی را دست‌کم در یکی از تیترهای متن بیاورید.")
        if key.isascii():  # addresses are written with Latin letters only, so a Persian keyword can never stand in one
            check(SEO, normalize(key).replace(" ", "-") in draft.slug.lower(), 3,
                  "کلمهٔ کلیدی در آدرس صفحه هست.", "کلمهٔ کلیدی را در آدرس صفحه بیاورید (فقط اگر صفحه هنوز منتشر نشده).")
    check(SEO, 0 < len(draft.slug) <= 60, 2, "آدرس صفحه کوتاه است.", "آدرس صفحه را کوتاه کنید (تا ۶۰ حرف).")
    check(SEO, len(title) >= 20 and len(full_title) <= 60, 6, "طول عنوان خوب است.",
          f"عنوان با نام سایت {fa(len(full_title))} حرف است؛ خود عنوان دست‌کم ۲۰ و همراه نام سایت تا ۶۰ حرف باشد.")
    length = len(draft.seo_description)
    check(SEO, 80 <= length <= 160, 6, "طول توضیح متا خوب است.",
          "«توضیح متا» بنویسید: ۸۰ تا ۱۶۰ حرف که بگوید خواننده چه چیزی پیدا می‌کند." if not length
          else f"توضیح متا {fa(length)} حرف است؛ بین ۸۰ تا ۱۶۰ حرف باشد.")
    for value, others, weight, good, todo in (
            (title, other_titles, 5, "عنوان تکراری نیست.", "همین عنوان را «{}» هم دارد؛ عنوان را عوض کنید."),
            (key, other_keywords, 4, "کلمهٔ کلیدی تکراری نیست.", "همین کلمهٔ کلیدی را «{}» هم دارد؛ برای هر نوشته کلمهٔ خودش را بگذارید.")):
        if value:
            taken = dict(others).get(same(value))
            check(SEO, taken is None, weight, good, todo.format(taken))
    check(SEO, not draft.noindex, 12, "از موتورهای جستجو پنهان نیست.",
          "هشدار: این نوشته از گوگل پنهان است. اگر عمدی نیست، «در گوگل نشان داده نشود» را بردارید.")
    check(SEO, any(_internal(href) for href, _ in text.links), 5,
          "به صفحهٔ دیگری از همین سایت لینک داده است.", "دست‌کم به یک صفحهٔ مرتبط دیگر از سایت لینک بدهید.")
    check(SEO, any(_outbound(href) for href, _ in text.links), 2,
          "به منبعی بیرون از سایت لینک داده است.", "اگر منبعی دارید (مستندات یا مرجع)، به آن لینک بدهید.")
    alts = text.images + ([draft.image_alt] if draft.image else [])
    if alts:
        missing = sum(1 for alt in alts if not alt.strip())
        check(SEO, not missing, 5, "همهٔ عکس‌ها توضیح دارند.", f"{fa(missing)} عکس توضیح ندارد؛ بگویید در عکس چه دیده می‌شود.")

    # ---------- reading
    wanted = 300 if draft.article else 100
    check(READ, words >= wanted, 8, f"طول متن خوب است ({fa(words)} کلمه).", f"متن {fa(words)} کلمه است؛ دست‌کم {fa(wanted)} کلمه بنویسید.")
    levels = [1] + [level for level, _ in headings]  # the title of the page is the h1
    check(READ, all(after <= before + 1 for before, after in zip(levels, levels[1:])) and 1 not in levels[1:], 4,
          "ترتیب تیترها درست است.", "ترتیب تیترها را درست کنید: اول تیتر بزرگ، زیر آن تیتر میانه و بعد تیتر کوچک.")
    if words >= 300:
        check(READ, len(headings) >= 2, 5, "متن با تیتر بخش‌بندی شده است.", "متن را با دست‌کم دو تیتر بخش‌بندی کنید.")
    if paragraphs:
        long = sum(1 for paragraph in paragraphs if len(paragraph.split()) > 120)
        check(READ, not long, 3, "پاراگراف‌ها کوتاه‌اند.", f"{fa(long)} پاراگراف بلند است؛ هر کدام را به دو پاراگراف کوتاه‌تر بشکنید.")
    if words >= 150:
        check(READ, text.lists or text.tables, 3, "متن فهرست یا جدول دارد.", "مرحله‌ها یا مقایسه‌ها را به‌صورت فهرست یا جدول بنویسید.")

    # ---------- AI search and agents
    check(AI, any(8 <= len(part.split()) <= 60 for part in opening), 6, "در ابتدای متن پاسخ کوتاه و مستقیم هست.",
          "در ابتدای متن، پیش از اولین تیتر، در یک پاراگراف کوتاه (۸ تا ۶۰ کلمه) مستقیم جواب بدهید.")
    answered = len(questions(text)) + len(draft.faq)
    asks = draft.faq or any(_is_question(words_, "") for _, words_ in headings) or any("qa" in css for _, _, css in text.pieces)
    check(AI, asks, 4, "تیتر پرسشی دارد.", "دست‌کم یک تیتر را به شکل سؤال خواننده بنویسید و با «؟» تمام کنید.")
    check(AI, answered >= 2, 4, "بخش پرسش و پاسخ دارد.", "دست‌کم دو سؤال پرتکرار را با جوابشان بنویسید (بلوک «پرسش و پاسخ»).")
    if draft.article:
        check(AI, draft.summary.strip(), 4, "خلاصه دارد.", "یکی دو جمله در «خلاصه» بنویسید.")
        # The article page prints the teacher of the site and the day of the last change by itself; only the name can be missing.
        check(AI, seo.teacher().strip(), 2, "نام نویسنده و تاریخ زیر عنوان دیده می‌شود.",
              "نام نویسنده خالی است؛ آن را در «متن‌های سایت» بنویسید.")
    if text.links:
        vague = sum(1 for href, words_ in text.links if same(words_) in VAGUE or not words_.strip() or words_.strip() == href)
        check(AI, not vague, 3, "نوشتهٔ لینک‌ها گویا است.",
              f"{fa(vague)} لینک نوشتهٔ گویا ندارد («اینجا» یا خود آدرس)؛ بنویسید لینک به چه می‌رود.")
    if text.tables:
        check(AI, text.headed_tables == text.tables, 2, "جدول‌ها تیتر ستون دارند.", "ردیف اول جدول را تیتر ستون‌ها کنید.")
    return checks


def score(checks):
    total = sum(check.weight for check in checks)
    return round(100 * sum(check.weight for check in checks if check.ok) / total) if total else 0


def level(number):
    return "good" if number >= 80 else "fair" if number >= 50 else "poor"


def main_problem(checks):
    failed = [check for check in checks if not check.ok]
    return max(failed, key=lambda check: check.weight).text if failed else ""
