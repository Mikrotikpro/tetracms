/* The editor of articles, pages and courses: TinyMCE in the colours of the panel, and the picture library. */
(() => {
  const root = document.currentScript.src.replace(/panel\/editor[^/]*\.js.*$/, ""), base = root + "vendor/tinymce";
  const field = () => document.querySelector(".rich-editor");
  const upload = (blobInfo) => {
    const data = new FormData();
    data.append("file", blobInfo.blob(), blobInfo.filename());
    return fetch(field().dataset.upload, {
      method: "POST", body: data, headers: { "X-CSRFToken": document.querySelector("[name=csrfmiddlewaretoken]").value },
    }).then((r) => r.json().then((j) => (r.ok ? j.location : Promise.reject({ message: j.error, remove: true }))));
  };

  // The skin reads these variables, so it follows light and dark by itself. The server has only the light skin.
  const skin = {
    "background-color": "surface", "background-elevated": "surface", "background-secondary": "sunken", "border-color": "line", "border-color-light": "line",
    "separator-color": "line", "tinymce-border-color": "field", "color-black": "fg", "text-color": "fg", "text-color-muted": "quiet", "color-tint": "focus",
    "keyboard-focus-outline-color": "focus", "field-background-color": "surface", "pop-background-color": "surface", "pop-border-color": "line",
    "menu-background-color": "surface", "dialog-background-color": "surface", "dialog-body-link-color": "link", "dialog-body-link-hover-color": "fg", "link-color": "link",
    "statusbar-background-color": "surface", "statusbar-text-color": "quiet", "statusbar-resize-handle-color": "quiet", "statusbar-logo-color": "quiet",
    "toggled-background-color": "info-bg", "toolbar-button-bespoke-background-color": "sunken", "toolbar-button-chevron-color": "quiet",
    "toolbar-button-disabled-text-color": "field", "collection-group-label-background-color": "sunken", "content-frame-background-color": "surface",
    "tooltip-background-color": "fg", "tooltip-text-color": "page", "textfield-disabled-background-color": "sunken", "field-disabled-text-color": "quiet",
    "listboxfield-disabled-background-color": "sunken", "selectfield-disabled-background-color": "sunken", "checkbox-selected-color": "focus", "checkbox-unselected-color": "field",
    "insert-table-picker-border-color": "field", "insert-table-picker-label-color": "quiet",
    "collection-list-item-active-background-color": "info-bg", "collection-list-item-active-text-color": "info",
  };
  const button = { primary: ["action", "on-action", "field"], secondary: ["surface", "fg", "field"] };
  for (const [kind, [ground, text, edge]] of Object.entries(button)) for (const when of ["", "-focus", "-hover", "-active", "-disabled"]) {
    skin[`button-${kind}${when}-background-color`] = ground;
    skin[`button-${kind}${when}-text-color`] = when === "-disabled" && kind === "secondary" ? "quiet" : text;
    skin[`button-${kind}${when}-border-color`] = edge;
  }
  for (const when of ["", "-focus", "-hover", "-active"]) skin[`button-naked${when}-text-color`] = "fg";
  for (const when of ["-focus", "-hover", "-active"]) for (const what of ["background", "border"]) skin[`button-naked${when}-${what}-color`] = "sunken";
  const paint = () => {
    const sheet = document.createElement("style");
    sheet.textContent = `html .tox{${Object.entries(skin).map(([name, value]) => `--tox-private-${name}:var(--ui-${value})`).join(";")};
      --tox-private-dialog-backdrop-background-color:#0a101cb3;--tox-private-throbber-busy-background-color:#0a101c66;--tox-private-font-stack:Rubik,Tahoma,sans-serif}
      .content-library{width:min(960px,calc(100vw - 24px));max-height:calc(100dvh - 24px);box-sizing:border-box;padding:20px;border:1px solid var(--ui-field);border-radius:12px;background:var(--ui-surface);color:var(--ui-fg)}
      .content-library input[type=text]{box-sizing:border-box}.content-library::backdrop{background:#0a101cb3}.content-library .ui-pics{max-height:44dvh;overflow:auto;padding:4px;align-content:start}.content-library .ui-pics label{cursor:pointer;position:relative}`;
    document.head.append(sheet);
  };

  // The text itself is in a frame of its own, which knows nothing of the panel's colours.
  const night = matchMedia("(prefers-color-scheme: dark)");
  const dark = () => { const theme = document.documentElement.dataset.theme; return theme === "dark" || (theme !== "light" && night.matches); };
  const follow = (ed) => {
    // Without a result: an answer of false would stop the editor's own handlers of "init", and with them the toolbar.
    const set = () => { ed.getDoc()?.documentElement.classList.toggle("dark", dark()); };
    ed.on("init", set);
    night.addEventListener("change", set);
    new MutationObserver(set).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  };
  const face = (file, weight, range) => `@font-face{font-family:Rubik;src:url(${root}fonts/${file}.woff2) format("woff2");font-weight:${weight};font-display:swap${range ? ";unicode-range:U+0000-00FF,U+2000-200B,U+2010-206F" : ""}}`;
  const content = [
    face("rubik-r", "100 500"), face("rubik", "600 900"), face("rubik-la-r", "100 500", true), face("rubik-la", "600 900", true),
    "html{background:#fff;color-scheme:light}html.dark{background:#151f30;color-scheme:dark}",
    "body{font:16px/2 Rubik,Tahoma,sans-serif;max-width:760px;margin:16px auto;padding:0 12px;color:#131d31}html.dark body{color:#e8edf4}",
    "a{color:#1d4e89}html.dark a{color:#93c4f7}html.dark figure figcaption{color:#aab6c8}figure figcaption{color:#525d70}",
    "code{background:#eceff4;color:inherit}html.dark code{background:#1e2a3f}",
    "body pre,body pre[class*=language-]{direction:ltr;text-align:left;background:#0a101c;color:#e9edf1;padding:14px;border:1px solid #2c3950;border-radius:8px;white-space:pre-wrap}pre code,html.dark pre code{background:none}",
    "img{max-width:100%;height:auto}",
  ].join("");

  /* The library: a box with pictures to choose from. done(picture, description) gets the choice. */
  const library = (() => {
    const address = () => field().dataset.upload.replace(/academy\/article\/upload-image\/$/, "cms/libraryimage/choose/");
    let box, done, page, asked = 0;
    const $ = (selector) => box.querySelector(selector);
    const show = async (more) => {
      const mine = (asked += 1), list = $(".ui-pics"), status = $("[role=status]");
      if (!more) { page = 1; list.replaceChildren(); $(".content-next").hidden = true; $("[name=description]").value = ""; }
      status.textContent = "در حال آوردن عکس‌ها…";
      let answer;
      try {
        const reply = await fetch(`${address()}?${new URLSearchParams({ q: $("[name=q]").value, page })}`);
        if (reply.status === 403) answer = { problem: "نقش شما اجازهٔ دیدن کتابخانهٔ عکس را ندارد. از مدیر کل بخواهید." };
        else answer = await reply.json();
      } catch { answer = { problem: "عکس‌ها نیامدند. اینترنت را ببینید و دوباره جست‌وجو را بزنید." }; }
      if (mine !== asked) return;
      if (answer.problem) { status.textContent = answer.problem; return; }
      for (const picture of answer.items) {
        const item = document.createElement("li"), label = document.createElement("label"), radio = document.createElement("input");
        const image = document.createElement("img"), name = document.createElement("b");
        Object.assign(radio, { type: "radio", name: "picture", className: "visually-hidden" });
        radio.addEventListener("change", () => { box.picture = picture; $("[name=description]").value = picture.title; $(".is-main").disabled = false; });
        Object.assign(image, { src: picture.url, alt: "", loading: "lazy" });
        name.textContent = picture.name; name.dir = "auto";
        label.append(radio, image, name); item.append(label); list.append(item);
      }
      page = answer.next;
      $(".content-next").hidden = !page;
      status.textContent = list.children.length ? "" : $("[name=q]").value ? "عکسی با این کلمه پیدا نشد." : "کتابخانه هنوز خالی است. از «کتابخانهٔ عکس» در منوی پنل عکس اضافه کنید.";
    };
    const build = () => {
      box = document.createElement("dialog");
      box.className = "content-library";
      box.setAttribute("aria-labelledby", "content-library-title");
      box.innerHTML = `<h2 id="content-library-title">کتابخانهٔ عکس</h2>
        <form class="ui-field" role="search"><label for="content-library-q">جست‌وجو در توضیح عکس‌ها</label><div class="ui-acts"><input id="content-library-q" name="q" type="text"><button class="ui-btn">جست‌وجو</button></div></form>
        <p role="status"></p><ul class="ui-pics" aria-label="عکس‌ها"></ul><p><button class="ui-btn content-next" type="button" hidden>عکس‌های بیشتر</button></p>
        <form method="dialog"><div class="ui-field"><label for="content-library-d">توضیح عکس برای نابیناها و گوگل</label><input id="content-library-d" name="description" type="text" maxlength="150"></div>
        <div class="ui-acts"><button class="ui-btn is-main" value="use" disabled>گذاشتن در متن</button><button class="ui-btn" value="" formnovalidate>بستن</button></div></form>`;
      (document.querySelector("#container") || document.body).append(box);
      $("[role=search]").addEventListener("submit", (e) => { e.preventDefault(); $(".is-main").disabled = true; show(); });
      $(".content-next").addEventListener("click", () => show(true));
      box.addEventListener("close", () => { if (box.returnValue === "use" && box.picture) done(box.picture, $("[name=description]").value.trim()); });
      // The editor's own boxes pull the focus back to themselves; keys and focus in here are not their business.
      for (const name of ["focusin", "keydown"]) box.addEventListener(name, (e) => e.stopPropagation());
    };
    return (callback) => {
      if (!box) build();
      done = callback; box.picture = null; box.returnValue = "";
      $(".is-main").disabled = true;
      box.showModal();
      show();
    };
  })();

  // One set of options for the classic text and for every text block (panel/blocks.js).
  const options = (more) => ({
    license_key: "gpl", base_url: base, suffix: ".min", language: "fa", language_url: base + "/langs/fa.js",
    directionality: "rtl", promotion: false, branding: false, menubar: false, height: 620, convert_urls: false,
    link_target_list: false, plugins: "lists link image table code directionality codesample autolink wordcount searchreplace fullscreen",
    toolbar: "blocks | bold italic | bullist numlist blockquote | link image library table codesample | ltr rtl | removeformat undo redo | searchreplace code fullscreen",
    block_formats: "متن=p;تیتر ۲=h2;تیتر ۳=h3;تیتر ۴=h4;دستور=pre",
    codesample_languages: [{ text: "Terminal", value: "bash" }],
    image_caption: true, image_dimensions: false, images_upload_handler: upload, automatic_uploads: true, paste_data_images: true,
    file_picker_types: "image", file_picker_callback: (callback) => library((picture, alt) => callback(picture.url, { alt })),
    content_style: content,
    setup: (ed) => {
      follow(ed);
      ed.on("init", () => { ed.opened = ed.getContent(); });  // blocks.js asks whether the text was changed
      if (more.setup) more.setup(ed);
      ed.ui.registry.addButton("library", {
        icon: "gallery", tooltip: "کتابخانهٔ عکس",
        onAction: () => library((picture, alt) => {
          ed.focus();
          ed.insertContent(ed.dom.createHTML("img", { src: picture.url, alt, width: picture.width, height: picture.height }));
        }),
      });
      if (!more.target) ed.on("init input change undo redo", () => { ed.save(); document.dispatchEvent(new Event("editor-change")); });
    },
    ...(more.target ? { target: more.target, height: 320 } : { selector: ".rich-editor" }),
  });
  window.panelEditor = { options, library: (callback) => library(callback) };

  addEventListener("DOMContentLoaded", () => {
    if (!field()) return;
    paint();
    tinymce.init(options({}));
  });
})();
