/* Sends a video in pieces from the lesson form. The server knows how much has arrived, so a lost connection or a reload costs one piece at most. */
(() => {
  "use strict";
  const GB = 1024 ** 3, MB = 1024 ** 2, SAMPLE = 64 * 1024, STALLED = 90000;
  const fa = value => String(value).replace(/\d/g, digit => "۰۱۲۳۴۵۶۷۸۹"[digit]).replace(".", "٫");
  const size = bytes => bytes >= GB ? fa(Number((bytes / GB).toFixed(1))) + " گیگابایت" : bytes >= MB ? fa(Math.round(bytes / MB)) + " مگابایت" : fa(Math.ceil(bytes / 1024)) + " کیلوبایت";
  const sleep = (seconds, box) => new Promise(done => { box.wake = done; setTimeout(done, seconds * 1000); });
  const boxes = new Set();
  let line = Promise.resolve(); // one file at a time; the others wait
  let old = null; // unfinished uploads of this person, asked once per page

  function el(tag, attributes = {}, ...children) {
    const node = document.createElement(tag);
    for (const [name, value] of Object.entries(attributes)) {
      if (name === "onclick") node.addEventListener("click", value);
      else if (value !== false && value != null) node.setAttribute(name, value === true ? "" : value);
    }
    node.append(...children.filter(child => child != null));
    return node;
  }
  const button = (text, onclick, kind = "") => el("button", { type: "button", class: "ui-btn " + kind, onclick }, text);

  function note(title, text, kind, link) {
    return el("div", { class: "ui-note " + kind, role: kind === "is-bad" ? "alert" : "status" }, el("p", {}, el("b", {}, title), " ", text, " ", link));
  }

  function minutesOf(file) {
    return new Promise(done => {
      const video = document.createElement("video"), address = URL.createObjectURL(file);
      const end = () => { URL.revokeObjectURL(address); done(Number.isFinite(video.duration) ? Math.max(1, Math.round(video.duration / 60)) : null); };
      video.preload = "metadata";
      video.onloadedmetadata = video.onerror = end;
      setTimeout(end, 20000);
      video.src = address;
    });
  }

  /* The same sum as Store.state() makes on the server: both ends of what has arrived. */
  async function sampleOf(file, offset) {
    const end = Math.min(SAMPLE, offset), start = Math.max(offset - SAMPLE, 0);
    const bytes = await new Blob([file.slice(0, end), file.slice(start, start + end)]).arrayBuffer();
    return [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map(byte => byte.toString(16).padStart(2, "0")).join("");
  }

  class Box {
    constructor(root) {
      this.root = root;
      this.input = root.querySelector("input");
      this.data = root.dataset;
      this.form = this.input.form;
      this.area = el("div");
      this.live = el("p", { class: "visually-hidden", role: "status" });
      const help = document.getElementById(this.input.id + "_helptext");
      const wrong = root.closest(".form-row, .fieldBox")?.querySelector(".errorlist");
      this.manual = el("details", { class: "upload-path", open: !!wrong }, el("summary", {}, "فایل را با SFTP گذاشته‌اید؟"));
      this.input.dir = "ltr";
      this.input.addEventListener("change", () => { if (!this.busy) this.idle(); });
      this.manual.append(this.input);
      if (help) this.manual.append(help);
      root.append(this.area, this.live, this.manual);
      this.stored = this.input.value;
      root.addEventListener("dragover", event => { event.preventDefault(); root.querySelector(".ui-drop")?.classList.add("is-over"); });
      root.addEventListener("dragleave", () => root.querySelector(".ui-drop")?.classList.remove("is-over"));
      root.addEventListener("drop", event => {
        event.preventDefault();
        root.querySelector(".ui-drop")?.classList.remove("is-over");
        if (event.dataTransfer.files.length && !this.busy) this.choose(event.dataTransfer.files[0]);
      });
      boxes.add(this);
      this.idle();
    }

    /* ---- what the person sees */

    show(...nodes) {
      const focused = this.area.contains(document.activeElement);
      this.area.replaceChildren(...nodes.filter(Boolean));
      if (focused) (this.area.querySelector("button, input")?.focus());
      guard();
    }

    picker(text, kind = "ui-btn") {
      const id = this.input.id + "_file";
      const file = el("input", { type: "file", id, accept: "video/mp4,video/webm,.mp4,.m4v,.webm", class: "upload-file" });
      file.addEventListener("change", () => { if (file.files.length) this.choose(file.files[0]); });
      return [file, el("label", { class: kind, for: id }, text)];
    }

    card(name, badge, kind, percent, text, ...actions) {
      this.bar = percent == null ? null : el("progress", { class: "ui-progress " + kind, max: 100, value: percent, "aria-label": "پیشرفت فرستادن ویدیو" });
      this.text = el("div", { class: "ui-quiet" }, ...[text].flat());
      return el("div", { class: "ui-file" },
        el("div", { class: "ui-head" }, el("span", { class: "ui-ltr" }, name), el("span", { class: "ui-badge " + (kind || "is-info") }, badge)),
        this.bar, this.text, el("div", { class: "ui-acts" }, ...actions.flat()));
    }

    get percent() { return this.file ? Math.floor(this.offset * 100 / this.file.size) : 0; }

    say(text) { if (this.live.textContent !== text) this.live.textContent = text; }

    /* Nothing is on its way: an empty box, or the video that the lesson has. */
    idle(message) {
      this.busy = false;
      this.file = this.key = null;
      this.offset = 0;
      const name = this.input.value;
      if (!name) {
        const drop = matchMedia("(pointer:coarse)").matches ? "" : "فایل ویدیو را این‌جا بکشید، یا";
        this.show(message, el("div", { class: "ui-drop" }, drop && el("p", {}, drop), ...this.picker(drop ? "انتخاب فایل" : "انتخاب ویدیو از گوشی"),
          el("p", { class: "ui-help" }, "MP4، M4V یا WebM، تا ۴ گیگابایت")));
        return;
      }
      const same = name === this.stored, known = this.done?.video === name ? this.done : same ? { label: this.data.label, size: this.data.size } : {};
      const text = this.done?.video === name ? this.done.text : known.size || (same ? "این فایل روی سرور پیدا نشد." : "بعد از ذخیره بررسی می‌شود.");
      this.show(message, this.card(known.label || name, known.size ? "آماده" : "بررسی نشده", known.size ? "is-ok" : "is-wait", null, text,
        this.picker("گذاشتن ویدیوی دیگر"), button("برداشتن از درس", () => {
          this.input.value = "";
          this.idle(note("از این درس برداشته می‌شود.", "برای ثبت، «ذخیره» را بزنید. خود فایل در «فایل‌های ویدیو» می‌ماند.", ""));
        }, "is-remove")));
    }

    offer(info, message) {
      this.old = info;
      const percent = Math.floor(info.offset * 100 / info.size);
      this.show(message || note(`${fa(percent)}٪ از یک ویدیو از قبل فرستاده شده.`, info.place ? "همان فایل را دوباره انتخاب کنید تا از همان‌جا ادامه پیدا کند." : "اگر برای این درس است، همان فایل را دوباره انتخاب کنید تا از همان‌جا ادامه پیدا کند.", "is-wait"),
        this.card(info.name, "نیمه‌تمام", "is-wait", percent, `${size(info.offset)} از ${size(info.size)}، آخرین بار ${info.when}. دو روز نگه داشته می‌شود.`,
          this.picker("انتخاب همان فایل"), button("پاک کردن نیمه‌تمام", async () => { await this.drop(info.key); this.forget(info); this.idle(); }, "is-remove")));
    }

    waiting(badge, text, ...actions) {
      this.show(this.card(this.file.name, badge, "is-wait", this.percent, text, ...actions, button("لغو", () => this.cancel(), "is-quiet")));
    }

    sending() {
      this.show(this.card(this.file.name, "در حال فرستادن", "", this.percent, "", button("توقف", () => this.pause()), button("لغو", () => this.cancel(), "is-quiet")));
      this.progress(0);
    }

    progress(extra) {
      const sent = Math.min(this.offset + extra, this.file.size), percent = Math.floor(sent * 100 / this.file.size);
      const speed = (sent - this.begin.offset) / Math.max((performance.now() - this.begin.time) / 1000, 1);
      const left = (this.file.size - sent) / speed / 60;
      const time = !(speed > 0) || sent - this.begin.offset < MB ? "" : left < 1 ? "، کمتر از یک دقیقهٔ دیگر" : left < 90 ? `، حدود ${fa(Math.ceil(left))} دقیقهٔ دیگر` : `، حدود ${fa(Math.round(left / 60))} ساعت دیگر`;
      if (!this.bar) return;
      this.bar.value = percent;
      this.text.textContent = `${fa(percent)}٪، ${size(sent)} از ${size(this.file.size)}${time}. این صفحه را باز نگه دارید.`;
      this.say(`${fa(Math.floor(percent / 25) * 25)}٪ فرستاده شد`);
    }

    stopped(title, text, link, again = "ادامه") {
      this.busy = false;
      this.show(note(title, text, "is-bad", link), this.card(this.file.name, "فرستاده نشد", "is-bad", this.percent, this.input.value ? "ویدیوی قبلی درس سر جایش است." : this.key ? "آنچه رسیده دو روز نگه داشته می‌شود." : "",
        button(again, () => this.run()), button("لغو", () => this.cancel(), "is-quiet")));
    }

    /* ---- talking to the server */

    step(name, key = this.key) { return this.data.step.replace("0".repeat(32), key) + name + "/"; }

    /* Always answers: {status, json, wait}. Status 0 means no connection; no json means that somebody else answered (login page, Nginx). */
    call(url, body, progress) {
      return new Promise(done => {
        const request = this.request = new XMLHttpRequest();
        let timer;
        const alive = () => { clearTimeout(timer); timer = setTimeout(() => request.abort(), STALLED); };
        request.open(body === undefined ? "GET" : "POST", url);
        if (body !== undefined) request.setRequestHeader("X-CSRFToken", this.form.querySelector("[name=csrfmiddlewaretoken]").value);
        if (body instanceof Blob) request.setRequestHeader("Content-Type", "application/octet-stream");
        request.upload.onprogress = event => { alive(); progress?.(event.loaded); };
        request.onloadend = () => {
          clearTimeout(timer);
          let json = null;
          try { json = JSON.parse(request.responseText); } catch { /* not ours */ }
          done({ status: request.status, json, wait: Number(request.status && request.getResponseHeader("Retry-After")) || 0 });
        };
        alive();
        request.send(body);
      });
    }

    /* After a new login the token in this page is stale, also for saving the form. */
    async refresh() {
      const { json } = await this.call(this.data.unfinished);
      if (!json?.token) return false;
      document.querySelectorAll("[name=csrfmiddlewaretoken]").forEach(field => { field.value = json.token; });
      return true;
    }

    async drop(key) {
      const { json } = await this.call(this.step("cancel", key), "");
      if (!json && await this.refresh()) await this.call(this.step("cancel", key), "");
    }

    /* Repeats until the server has given a real answer. Null: stopped or cancelled meanwhile. */
    async ask(makeUrl, makeBody, progress) {
      for (let failures = 0, refreshed = false; ;) {
        const { status, json, wait } = await this.call(makeUrl(), makeBody(), progress);
        if (!this.going) return null;
        if (json && (json.code || status === 200)) return { status, json };
        failures++;
        if (status === 0) {
          this.waiting("منتظر اینترنت", `${fa(this.percent)}٪ رسیده و سر جایش می‌ماند. به‌محض وصل شدن، خودش ادامه می‌دهد.`,
            button("اتصال دوباره", () => this.wake()), button("توقف", () => this.pause()));
          await sleep(Math.min(2 ** failures, 30), this);
        } else if (status === 200 || status === 403) {
          if (refreshed || !await this.refresh()) {
            if (!this.going) return null;
            this.stale = true;
            this.stopped("از پنل بیرون رفته‌اید.", "در یک برگهٔ دیگر دوباره وارد شوید، بعد این‌جا «ادامه» را بزنید.");
            return null;
          }
          refreshed = true;
          continue;
        } else if (failures > 10) {
          this.stopped("سرور جواب درستی نمی‌دهد.", "چند دقیقهٔ دیگر «ادامه» را بزنید.");
          return null;
        } else {
          for (let seconds = Math.max(wait, Math.min(5 * failures, 30)); seconds > 0 && this.going; seconds--) {
            const text = `سرور شلوغ است. ${fa(seconds)} ثانیهٔ دیگر خودش ادامه می‌دهد.`;
            if (this.text.dataset.busy) this.text.textContent = text;
            else { this.waiting("کمی صبر", text, button("توقف", () => this.pause())); this.text.dataset.busy = "1"; }
            await sleep(1, this);
          }
        }
        if (!this.going) return null;
        this.sending();
      }
    }

    refused(json) {
      const link = !this.data.list ? null : json.code === "space" ? el("a", { href: this.data.list + "?unused=1", target: "_blank" }, "فایل‌های ویدیو") : json.code === "yours" ? el("a", { href: this.data.list, target: "_blank" }, "نیمه‌تمام‌های شما") : null;
      const lost = json.code === "unknown" || json.code === "broken";
      if (lost) { this.key = null; this.offset = 0; }
      this.stopped("ویدیو فرستاده نشد.", json.error, link, lost ? "فرستادن از اول" : "ادامه");
    }

    /* ---- the work */

    async choose(file) {
      const extension = file.name.includes(".") ? file.name.split(".").pop().toLowerCase() : "";
      const refuse = (title, text) => this.old ? this.offer(this.old, note(title, text, "is-bad")) : this.idle(note(title, text, "is-bad"));
      if (!this.data.extensions.split(" ").includes(extension)) return refuse(`«${file.name}» پذیرفته نمی‌شود.`, "ویدیو را به MP4 تبدیل کنید و دوباره انتخاب کنید.");
      if (!file.size) return refuse("این فایل خالی است.", "یک بار بازش کنید و ببینید پخش می‌شود.");
      if (file.size > this.data.max) return refuse(`این فایل ${size(file.size)} است.`, "بیشترین اندازه ۴ گیگابایت است. با کیفیت 1080p خروجی بگیرید یا درس را دو قسمت کنید.");
      const known = await this.find(file);
      if (this.old && !known) return refuse("این همان فایل نیست.", "همان فایل را انتخاب کنید، یا نیمه‌تمام را پاک کنید و از اول بفرستید.");
      this.file = file;
      this.key = known?.key;
      this.offset = known?.offset || 0;
      this.minutes = minutesOf(file);
      if (known) this.forget(known);
      this.old = null;
      this.run();
    }

    /* An unfinished upload of this very file, wherever it was begun. */
    async find(file) {
      for (const info of this.old ? [this.old] : old || []) {
        if (info.size !== file.size || (!this.old && [...boxes].some(box => box.key === info.key))) continue;
        const { json } = await this.call(this.step("state", info.key));
        if (json?.sample && (globalThis.crypto?.subtle ? await sampleOf(file, json.offset) === json.sample : info.name === file.name)) return json;
      }
      return null;
    }

    forget(info) {
      old = (old || []).filter(item => item.key !== info.key);
      this.old = null;
    }

    async run() {
      const turn = line;
      let free;
      line = new Promise(done => { free = done; });
      this.busy = this.going = true;
      const mine = this.turn = {};
      this.waiting("در صف", "بعد از ویدیوی قبلی فرستاده می‌شود.");
      await turn;
      try { if (this.going && this.turn === mine) await this.send(); } finally { free(); }
    }

    async send() {
      this.begin = { offset: this.offset, time: performance.now() };
      this.sending();
      if (this.stale) this.stale = !await this.refresh();
      let answer;
      if (!this.key) {
        answer = await this.ask(() => this.data.start, () => new URLSearchParams({ name: this.file.name, size: this.file.size, place: this.lesson() }));
        if (!answer) return;
        if (answer.json.code) return this.refused(answer.json);
        this.key = answer.json.key;
      }
      for (let jumps = 0; ;) {
        while (this.offset < this.file.size) {
          if (!this.root.isConnected) return this.cancel();
          answer = await this.ask(() => this.step("chunk") + "?offset=" + this.offset, () => this.file.slice(this.offset, this.offset + Number(this.data.chunk)), sent => this.progress(sent));
          if (!answer) return;
          if (answer.json.code && (answer.json.offset === undefined || ++jumps > 20)) return this.refused(answer.json);
          this.offset = answer.json.offset;
          this.progress(0);
        }
        this.show(this.card(this.file.name, "در حال بررسی", "", 100, "همه‌اش رسید. چند ثانیه بررسی می‌شود."));
        answer = await this.ask(() => this.step("finish"), () => "");
        if (!answer) return;
        if (answer.json.code !== "offset" || ++jumps > 20) break;
        this.offset = answer.json.offset;
      }
      if (answer.json.code) return this.refused(answer.json);
      await this.ready(answer.json);
    }

    async ready(json) {
      const field = document.getElementById(this.input.id.replace(/video$/, "minutes")), minutes = await this.minutes;
      const untouched = field && (field.value === field.defaultValue || field.value === this.filled);
      if (minutes && untouched) field.value = this.filled = String(minutes);
      this.input.value = json.video;
      this.done = { video: json.video, label: this.file.name, size: json.size, text: json.size + (minutes ? `، ${fa(minutes)} دقیقه. ${untouched ? "مدت درس خودش پر شد. " : ""}` : ". مدت این فایل خوانده نشد؛ خودتان بنویسید. ") + "برای دیده شدن در سایت، «ذخیره» را بزنید." };
      this.say("ویدیو کامل رسید. حالا می‌توانید ذخیره کنید.");
      this.idle();
    }

    pause() {
      this.going = this.busy = false;
      this.request?.abort();
      this.wake?.();
      this.waiting("متوقف", `${fa(this.percent)}٪ رسیده و دو روز نگه داشته می‌شود. می‌توانید درس را ذخیره کنید و بعداً ادامه بدهید.`, button("ادامه", () => this.run()));
    }

    async cancel() {
      const key = this.key;
      this.going = false;
      this.request?.abort();
      this.wake?.();
      if (key) await this.drop(key);
      this.idle();
    }

    /* The number of the lesson, or "" while it is not saved. */
    lesson() {
      const field = document.getElementById(this.input.id.replace(/video$/, "id"));
      return field ? field.value : location.pathname.match(/\/lesson\/(\d+)\/change\//)?.[1] || "";
    }
  }

  /* Saving would cut off what is on its way. */
  function guard() {
    const busy = [...boxes].some(box => box.busy);
    document.querySelectorAll(".submit-row").forEach(row => {
      row.querySelectorAll("input, button").forEach(item => { item.disabled = busy; });
      let why = row.querySelector(".upload-why");
      if (busy && !why) row.append(why = el("span", { class: "ui-quiet upload-why" }, "بعد از رسیدن ویدیو می‌توانید ذخیره کنید."));
      if (why) why.hidden = !busy;
    });
  }

  async function begin(root) {
    if (root.closest(".empty-form") || root.dataset.on) return;
    root.dataset.on = "1";
    const box = new Box(root);
    old ??= box.call(box.data.unfinished).then(({ json }) => json?.uploads || []);
    if (old instanceof Promise) { const found = await old; if (old instanceof Promise) old = found; }
    if (box.busy || box.file || !box.root.isConnected) return;
    const lesson = box.lesson(), shown = new Set([...boxes].map(other => other.old?.key));
    const info = old.find(item => !shown.has(item.key) && (item.place ? item.place === lesson : !box.input.value));
    if (info) box.offer(info);
  }

  let saving = false;
  document.addEventListener("submit", event => {
    if ([...boxes].some(box => box.busy && box.form === event.target)) event.preventDefault();
    else saving = true;
  }, true);
  addEventListener("beforeunload", event => {
    if (!saving && [...boxes].some(box => box.busy || (box.done && box.done.video === box.input.value))) event.preventDefault();
  });
  addEventListener("online", () => boxes.forEach(box => box.wake?.()));
  // A file dropped beside the box must not replace the page.
  for (const type of ["dragover", "drop"]) document.addEventListener(type, event => { if (event.dataTransfer?.types.includes("Files")) event.preventDefault(); });
  document.addEventListener("formset:added", event => event.target.querySelectorAll?.(".upload").forEach(begin));
  document.addEventListener("formset:removed", () => boxes.forEach(box => { if (!box.root.isConnected) { boxes.delete(box); if (box.file) box.cancel(); guard(); } }));
  const all = () => document.querySelectorAll(".upload").forEach(begin);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", all); else all();
})();
