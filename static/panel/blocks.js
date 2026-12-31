/* The block editor of articles and pages. The data is JSON in a hidden field; empty means the classic editor, whose text then counts.
   The server makes the public HTML (cms_core/blocks.py). Nothing here is written to the field before the person changes something. */
addEventListener("DOMContentLoaded", () => {
  const hidden = document.querySelector("input[name=blocks_json]"), body = document.querySelector("textarea.rich-editor[name=body]");
  if (!hidden || !body || !window.panelEditor) return;
  const stored = body.value;  // as the server sent it, before the editor tidies it
  const row = body.closest(".form-row") || body.parentElement;

  const el = (tag, props = {}, ...children) => {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
  };
  let counter = 0;
  const labelled = (words, input) => {
    input.id = input.id || "block-" + (counter += 1);
    return el("div", { className: "ui-field" }, el("label", { htmlFor: input.id, textContent: words }), input);
  };
  const button = (words, action, extra = {}) => {
    const node = el("button", { type: "button", className: "ui-btn", textContent: words, ...extra });
    node.addEventListener("click", action);
    return node;
  };

  let data = null;  // {v, blocks} in block mode
  const box = el("div", { className: "blocks-box", hidden: true }), list = el("ol", { className: "blocks" });
  const changed = () => {
    hidden.value = JSON.stringify(data);
    // For the advice about Google, which reads the text field.
    body.value = data.blocks.map(plain).join("\n");
    document.dispatchEvent(new Event("editor-change"));
  };
  const escape = (text) => String(text || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  // Close to what the server makes: the text of the classic editor when somebody goes back to it, and what the advice about Google reads.
  const lined = (value) => escape(String(value || "").trim()).replace(/\n/g, "<br>");
  const filled = (values) => (values || []).map((v) => String(v).trim()).filter(Boolean).map((v) => `<li>${escape(v)}</li>`).join("");
  const PLAIN = {
    text: (b) => b.html || "",
    heading: (b) => (b.text ? `<h${b.level || 2}>${escape(b.text)}</h${b.level || 2}>` : ""),
    image: (b) => (b.src ? `<figure><img src="${escape(b.src)}" alt="${escape(b.alt)}"${b.width && b.height ? ` width="${Number(b.width)}" height="${Number(b.height)}"` : ""}>${b.caption ? `<figcaption>${escape(b.caption)}</figcaption>` : ""}</figure>` : ""),
    list: (b) => (filled(b.items) ? `<${b.ordered ? "ol" : "ul"}>${filled(b.items)}</${b.ordered ? "ol" : "ul"}>` : ""),
    checklist: (b) => (filled(b.items) ? `<ul>${filled(b.items)}</ul>` : ""),
    table: (b) => {
      const rows = (b.rows || []).filter((cells) => cells.some((c) => String(c).trim()));
      const make = (cells, tag) => `<tr>${cells.map((c) => `<${tag}>${escape(c)}</${tag}>`).join("")}</tr>`;
      const head = b.header && rows.length > 1 ? 1 : 0;
      return rows.length ? `<table>${head ? `<thead>${make(rows[0], "th")}</thead>` : ""}<tbody>${rows.slice(head).map((r) => make(r, "td")).join("")}</tbody></table>` : "";
    },
    command: (b) => (b.code ? `<pre dir="ltr"><code>${escape(b.code)}</code></pre>` : ""),
    alert: (b) => (b.text ? `<blockquote><p>${lined(b.text)}</p></blockquote>` : ""),
    qa: (b) => (b.items || []).filter((i) => i.q && i.a).map((i) => `<h3>${escape(i.q)}</h3><p>${lined(i.a)}</p>`).join(""),
    button: (b) => (b.url && b.label ? `<p><a href="${escape(b.url)}">${escape(b.label)}</a></p>` : ""),
    video: (b) => (b.url ? `<p><a href="${escape(b.url)}">${escape(b.title || b.url)}</a></p>` : ""),
  };
  const plain = (b) => (PLAIN[b.type] ? PLAIN[b.type](b) : b.out || "");

  const text = (block, key, words, { rows = 0, type = "text", css = "" } = {}) => {
    const input = rows ? el("textarea", { rows, className: css }) : el("input", { type, className: css });
    input.value = block[key] || "";
    input.addEventListener("input", () => { block[key] = input.value; changed(); });
    return labelled(words, input);
  };
  const choice = (block, key, words, options, number) => {
    const select = el("select", {}, ...options.map(([value, name]) => el("option", { value, textContent: name })));
    select.value = String(block[key] ?? options[0][0]);
    select.addEventListener("change", () => { block[key] = number ? Number(select.value) : select.value; changed(); });
    return labelled(words, select);
  };
  const lines = (block, words) => {
    const input = el("textarea", { rows: 5 });
    input.value = (block.items || []).join("\n");
    input.addEventListener("input", () => { block.items = input.value.split("\n"); changed(); });
    return labelled(words + " (هر خط یک مورد)", input);
  };

  const table = (block) => {
    const holder = el("div"), grid = el("table"), head = el("input", { type: "checkbox", checked: !!block.header });
    block.rows = block.rows && block.rows.length ? block.rows : [["", ""], ["", ""]];
    head.addEventListener("change", () => { block.header = head.checked; changed(); });
    const draw = () => {
      grid.replaceChildren(...block.rows.map((cells, r) => el("tr", {}, ...cells.map((value, c) => {
        const input = el("input", { type: "text", value });
        input.setAttribute("aria-label", `ردیف ${r + 1}، ستون ${c + 1}`);
        input.addEventListener("input", () => { cells[c] = input.value; changed(); });
        return el("td", {}, input);
      }))));
    };
    const resize = (action) => () => { action(); draw(); changed(); };
    draw();
    holder.append(el("label", { className: "ui-check" }, head, el("span", { textContent: "ردیف اول تیتر ستون‌هاست" })), grid, el("div", { className: "ui-acts" },
      button("ردیف تازه", resize(() => block.rows.push(block.rows[0].map(() => "")))),
      button("ستون تازه", resize(() => block.rows.forEach((cells) => cells.push("")))),
      button("حذف ردیف آخر", resize(() => block.rows.length > 1 && block.rows.pop())),
      button("حذف ستون آخر", resize(() => block.rows[0].length > 1 && block.rows.forEach((cells) => cells.pop())))));
    return holder;
  };

  const questions = (block) => {
    const holder = el("div"), rows = el("div");
    block.items = block.items && block.items.length ? block.items : [{ q: "", a: "" }];
    const draw = () => rows.replaceChildren(...block.items.map((pair, i) => el("fieldset", {},
      el("legend", { textContent: `سؤال ${i + 1}` }), text(pair, "q", "سؤال"), text(pair, "a", "جواب", { rows: 3 }),
      button("حذف این سؤال", () => { block.items.splice(i, 1); draw(); changed(); }))));
    draw();
    holder.append(rows, button("سؤال تازه", () => { block.items.push({ q: "", a: "" }); draw(); changed(); }));
    return holder;
  };

  const picture = (block) => {
    const holder = el("div"), show = el("img", { alt: "" });
    const draw = () => { show.hidden = !block.src; if (block.src) show.src = block.src; };
    const alt = text(block, "alt", "توضیح عکس برای نابیناها و گوگل");
    draw();
    holder.append(show, button("انتخاب از کتابخانهٔ عکس", () => window.panelEditor.library((chosen, words) => {
      Object.assign(block, { src: chosen.url, alt: words, width: chosen.width, height: chosen.height });
      alt.querySelector("input").value = words;
      draw(); changed();
    })), alt, text(block, "caption", "زیرنویس (اختیاری)"));
    return holder;
  };

  const rich = (block, li) => {
    const area = el("textarea", { rows: 10, value: block.html || "" });
    const field = labelled("متن", area);
    // isDirty() is false again after a picture was uploaded, so the content is compared with what the editor showed last.
    let shown;  // unknown until the editor is open; opening it tidies the HTML, and that is not a change
    const sync = () => {
      const ed = tinymce.get(area.id);
      if (!ed || shown === undefined) return;
      const now = ed.getContent();
      if (now === shown) return;
      shown = block.html = now; changed();
    };
    li.start = () => tinymce.init(window.panelEditor.options({
      target: area,
      setup: (ed) => {
        ed.on("init", () => { shown = ed.getContent(); });
        ed.on("input change undo redo ExecCommand", sync);
      },
    }));
    li.flush = sync;
    li.stop = () => { sync(); tinymce.get(area.id)?.remove(); shown = undefined; };
    return field;
  };

  // type -> [name, a new block, the fields of one]
  const KINDS = {
    text: ["متن", () => ({ html: "" }), rich],
    heading: ["تیتر", () => ({ level: 2, text: "" }), (b) => el("div", {}, choice(b, "level", "اندازه", [[2, "تیتر بزرگ"], [3, "تیتر میانه"], [4, "تیتر کوچک"]], true), text(b, "text", "تیتر"))],
    image: ["عکس", () => ({ src: "", alt: "" }), picture],
    list: ["فهرست", () => ({ ordered: "", items: [] }), (b) => el("div", {}, choice(b, "ordered", "نوع", [["", "نقطه‌ای"], ["1", "شماره‌دار"]]), lines(b, "موردها"))],
    checklist: ["چک‌لیست", () => ({ items: [] }), (b) => lines(b, "کارها")],
    table: ["جدول", () => ({ header: true, rows: [["", ""], ["", ""]] }), table],
    command: ["دستور", () => ({ code: "" }), (b) => text(b, "code", "دستور", { rows: 5, css: "block-code" })],
    alert: ["هشدار", () => ({ tone: "info", text: "" }), (b) => el("div", {}, choice(b, "tone", "لحن", [["info", "نکته"], ["warn", "هشدار"]]), text(b, "text", "متن", { rows: 3 }))],
    qa: ["پرسش و پاسخ", () => ({ items: [{ q: "", a: "" }] }), questions],
    button: ["دکمه", () => ({ label: "", url: "" }), (b) => el("div", {}, text(b, "label", "نوشتهٔ دکمه"), text(b, "url", "آدرس، مثل /contact-form/ یا https://…", { type: "text", css: "block-code" }))],
    video: ["ویدیو", () => ({ url: "", title: "" }), (b) => el("div", {}, text(b, "url", "لینک ویدیوی آپارات", { type: "url", css: "block-code" }), text(b, "title", "نام ویدیو (اختیاری)"))],
  };

  const draw = () => {
    list.querySelectorAll("li").forEach((li) => li.stop?.());
    list.replaceChildren(...data.blocks.map((block, i) => {
      const [name, , fields] = KINDS[block.type] || [block.type, null, () => el("p", { textContent: "این بلوک مال بخشی است که الان خاموش است. متنش همان‌طور می‌ماند." })];
      const move = (to) => { [data.blocks[i], data.blocks[to]] = [data.blocks[to], data.blocks[i]]; draw(); changed(); list.children[to].querySelector(".blocks-move button:not([disabled])")?.focus(); };
      const li = el("li"), acts = el("div", { className: "ui-acts blocks-move" },
        button("بالا", () => move(i - 1), { disabled: i === 0, ariaLabel: `${name} ${i + 1}: بالا` }),
        button("پایین", () => move(i + 1), { disabled: i === data.blocks.length - 1, ariaLabel: `${name} ${i + 1}: پایین` }),
        button("حذف", () => { if (!confirm(`بلوک «${name}» حذف شود؟`)) return; data.blocks.splice(i, 1); draw(); changed(); }, { ariaLabel: `${name} ${i + 1}: حذف` }));
      li.append(el("div", { className: "blocks-head" }, el("b", { textContent: name }), acts), fields(block, li));
      return li;
    }));
    list.querySelectorAll("li").forEach((li) => li.start?.());
  };

  const add = el("select", { ariaLabel: "نوع بلوک تازه" }, ...Object.entries(KINDS).map(([value, [name]]) => el("option", { value, textContent: name })));
  box.append(list, el("div", { className: "blocks-add" }, add, button("افزودن بلوک", () => {
    data.blocks.push({ type: add.value, ...KINDS[add.value][1]() });
    draw(); changed();
    list.lastElementChild.querySelector("input, textarea, select")?.focus();
  })));

  const help = el("p", { className: "help", textContent: "" });
  const toggle = button("", () => {
    if (data) {
      if (!confirm("به ویرایشگر کلاسیک برگردیم؟ متن می‌ماند، ولی چیدمان بلوک‌ها پاک می‌شود و ظاهر ویژهٔ هشدار، چک‌لیست و ویدیو از بین می‌رود.")) return;
      const html = data.blocks.length ? body.value : "";
      list.querySelectorAll("li").forEach((li) => li.stop?.());
      data = null; hidden.value = "";
      tinymce.get(body.id)?.setContent(html);
      body.value = html;
    } else {
      const editor = tinymce.get(body.id);
      const now = editor?.getContent();  // "opened" is set in editor.js
      const html = editor?.opened !== undefined && now !== editor.opened ? now : stored;
      data = { v: 1, blocks: html.trim() ? [{ type: "text", html }] : [] };
      hidden.value = JSON.stringify(data);
    }
    show();
  });
  const show = () => {
    box.hidden = !data;
    row.classList.toggle("blocks-on", !!data);  // hides the classic editor, also when it arrives later
    toggle.textContent = data ? "برگشت به ویرایشگر کلاسیک" : "ویرایش بلوکی";
    help.textContent = data ? "متن از بلوک‌ها ساخته می‌شود." : "در ویرایش بلوکی، متن فعلی بی‌تغییر در یک بلوک «متن» می‌آید.";
    if (data) draw();
  };

  try { data = hidden.value ? JSON.parse(hidden.value) : null; } catch { data = null; }
  row.prepend(el("div", { className: "blocks-switch ui-acts" }, toggle, help));
  row.append(box);
  body.form.addEventListener("submit", () => list.querySelectorAll("li").forEach((li) => li.flush?.()));
  show();
});
