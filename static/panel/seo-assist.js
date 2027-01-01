/* The assistant beside the form of an article or page: the score, what to do, and how search and social media would show it.
   The server judges (cms_core/seo_panel.py) and saves nothing. Advice only: nothing here blocks saving. */
addEventListener("DOMContentLoaded", () => {
  const title = document.getElementById("id_seo_title"), set = document.querySelector("fieldset.seo-box");
  if (!title?.dataset.assist || !set) return;
  const form = title.form, el = (tag, props = {}, ...children) => {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
  };
  const number = el("p", { className: "assist-score" }), groups = el("div"), note = el("p", { className: "assist-note", textContent: "در حال بررسی…" });
  number.setAttribute("role", "status");
  const found = { url: el("u"), title: el("b"), text: el("span") };
  const social = { image: el("img", { alt: "" }), host: el("u"), title: el("b"), text: el("span") };
  set.append(el("div", { className: "assist" }, el("h3", { textContent: "دستیار سئو و هوش مصنوعی" }), number, note, groups,
    el("h4", { textContent: "در نتیجهٔ جستجو تقریباً این‌طور" }), el("div", { className: "assist-search" }, found.url, found.title, found.text),
    el("h4", { textContent: "وقتی لینک را می‌فرستید" }), el("div", { className: "assist-social" }, social.image, social.host, social.title, social.text)));

  const cut = (t, n) => (t.length > n ? t.slice(0, n) + "…" : t);
  const NAMES = ["title", "seo_title", "seo_description", "focus_keyword", "slug", "summary", "body", "blocks_json", "image_alt", "video_url"];
  const data = () => {
    const out = new FormData();
    out.set("kind", title.dataset.kind);
    out.set("pk", title.dataset.pk);
    NAMES.forEach((name) => { const field = form.elements[name]; if (field) out.set(name, field.value); });
    ["noindex", "image-clear"].forEach((name) => { if (form.elements[name]?.checked) out.set(name, "1"); });
    if (form.elements.image?.files?.length) out.set("has_image", "1");
    // The ready-made parts of a page, which visitors see around its text.
    [...form.elements].filter((f) => f.name?.startsWith("layout-")).forEach((f) => {
      if (f.type === "file") { if (f.files.length) out.set("has_layout_image", "1"); }
      else if (f.type !== "checkbox" || f.checked) out.set(f.name, f.value);
    });
    return out;
  };

  const show = (answer) => {
    number.textContent = `امتیاز: ${answer.score_text} از ۱۰۰`;
    number.dataset.level = answer.level;
    // What was opened stays open while the person types.
    const open = new Set([...groups.querySelectorAll("details[open] > summary b")].map((b) => b.textContent)), first = !groups.children.length;
    groups.replaceChildren(...answer.groups.map((group) => {
      const left = group.checks.filter((c) => !c.ok).length;
      return el("details", { open: first ? left > 0 : open.has(group.title) },
        el("summary", {}, el("b", { textContent: group.title }), " " + (left ? `${left.toLocaleString("fa")} مورد مانده` : "کامل")),
        el("ul", {}, ...group.checks.map((c) => el("li", { className: c.ok ? "ok" : "", textContent: c.text }))));
    }));
    const p = answer.preview;
    found.url.textContent = p.url;
    found.title.textContent = cut(p.title, 60);
    found.text.textContent = social.text.textContent = cut(p.text, 158);
    social.title.textContent = cut(p.social, 70);
    social.host.textContent = p.host;
    social.image.src = p.image;
    const file = form.elements.image?.files?.[0];
    if (file) social.image.src = URL.createObjectURL(file);
  };

  let timer = 0, running = null, last = "";
  const run = async () => {
    const body = data(), now = JSON.stringify([...body]);
    if (now === last) return;
    last = now;
    running?.abort();
    running = new AbortController();
    try {
      const answer = await fetch(title.dataset.assist, { method: "POST", body, signal: running.signal, credentials: "same-origin",
        headers: { "X-CSRFToken": form.elements.csrfmiddlewaretoken.value } });
      if (answer.status === 413) {
        note.textContent = "این متن بزرگ‌تر از آن است که هنگام نوشتن سنجیده شود. ذخیره کردن مثل همیشه کار می‌کند.";
        return;
      }
      if (!answer.ok) throw new Error(answer.status);
      show(await answer.json());
      note.textContent = "";
    } catch (error) {
      if (error.name === "AbortError") return;
      last = "";
      note.textContent = "امتیاز الان گرفته نشد. ذخیره کردن مثل همیشه کار می‌کند.";
    }
  };
  const later = () => { clearTimeout(timer); timer = setTimeout(run, 700); };
  ["input", "change", "editor-change", "formset:added", "formset:removed"].forEach((name) => document.addEventListener(name, later));
  later();
});
