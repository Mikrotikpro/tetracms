/* The page of backup and restore: sends a backup file in pieces, and looks again at a job that is on its way. */
(() => {
  "use strict";
  const fa = value => String(value).replace(/\d/g, digit => "۰۱۲۳۴۵۶۷۸۹"[digit]);
  const SAMPLE = 64 * 1024;
  const sleep = seconds => new Promise(done => setTimeout(done, seconds * 1000));

  /* ---- a job */
  const watch = document.getElementById("watch");
  if (watch) {
    const text = document.getElementById("watch_text");
    const counter = watch.querySelector("[data-seconds]");
    if (counter) {
      let left = Number(counter.dataset.seconds);
      setInterval(() => { if (left > 0) counter.textContent = fa(--left); }, 1000);
    }
    const look = async () => {
      let closed = false;
      try {
        const answer = await fetch(watch.dataset.url, { credentials: "same-origin", redirect: "manual", headers: { Accept: "application/json" } });
        if (answer.status === 503) {
          closed = true;
          text.textContent = "سایت برای بازیابی بسته است. چند دقیقهٔ دیگر خودش باز می‌شود.";
        } else if (answer.type === "opaqueredirect" || answer.status === 403) {
          text.textContent = "از پنل بیرون رفته‌اید (بعد از بازیابی همه باید دوباره وارد شوند). دوباره وارد شوید و به «بازیابی» بروید.";
          return;
        } else if (answer.ok) {
          if ((await answer.json()).watch !== watch.dataset.state) return location.reload();
        }
      } catch { /* no connection: try again */ }
      setTimeout(look, closed ? 10000 : 4000);
    };
    setTimeout(look, 3000);
  }

  /* ---- a file */
  const root = document.getElementById("upload");
  if (!root) return;
  const input = document.getElementById("backup_file");
  const box = document.getElementById("upload_box");
  const bar = box.querySelector("progress");
  const line = document.getElementById("upload_text");
  const again = document.getElementById("upload_again");
  const form = document.getElementById("upload_check");
  const token = () => root.querySelector("[name=csrfmiddlewaretoken]").value;
  const step = (name, key) => root.dataset.step.replace("0".repeat(32), key).replace(/state\/$/, name + "/");
  let busy = false;

  async function call(url, body) {
    const options = { credentials: "same-origin", redirect: "manual", headers: {} };
    if (body !== undefined) {
      options.method = "POST";
      options.body = body;
      options.headers["X-CSRFToken"] = token();
      if (body instanceof Blob) options.headers["Content-Type"] = "application/octet-stream";
    }
    const answer = await fetch(url, options);
    let json = null;
    try { json = await answer.json(); } catch { /* a login page or Nginx */ }
    return { status: answer.status, json };
  }

  /* The same sum as Store.state() makes on the server: both ends of what has arrived. */
  async function sampleOf(file, offset) {
    const end = Math.min(SAMPLE, offset), start = Math.max(offset - SAMPLE, 0);
    const bytes = await new Blob([file.slice(0, end), file.slice(start, start + end)]).arrayBuffer();
    return [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map(byte => byte.toString(16).padStart(2, "0")).join("");
  }

  async function find(file) {
    const { json } = await call(root.dataset.unfinished);
    if (json?.token) root.querySelectorAll("[name=csrfmiddlewaretoken]").forEach(field => { field.value = json.token; });
    for (const info of json?.uploads || []) {
      if (info.size !== file.size) continue;
      const state = (await call(step("state", info.key))).json;
      if (state?.sample && (globalThis.crypto?.subtle ? await sampleOf(file, state.offset) === state.sample : info.name === file.name)) return state;
    }
    return null;
  }

  function stop(text, retry) {
    busy = false;
    line.textContent = text;
    bar.classList.add("is-bad");
    again.hidden = !retry;
    input.disabled = false;
  }

  function show(offset, size) {
    const percent = Math.floor(offset * 100 / size);
    bar.value = percent;
    line.textContent = `${fa(percent)}٪ فرستاده شد. این صفحه را باز نگه دارید.`;
  }

  async function send(file) {
    busy = true;
    input.disabled = true;
    again.hidden = form.hidden = true;
    box.hidden = false;
    bar.classList.remove("is-bad");
    if (!file.name.toLowerCase().endsWith(".cmsbackup")) return stop("فقط فایل بکاپ با پسوند cmsbackup پذیرفته می‌شود.");
    if (!file.size || file.size > Number(root.dataset.max)) return stop("اندازهٔ این فایل پذیرفته نیست.");
    let info, failures = 0;
    try { info = await find(file); } catch { return stop("اتصال برقرار نشد.", true); }
    for (;;) {
      try {
        if (!info) {
          const answer = await call(root.dataset.start, new URLSearchParams({ name: file.name, size: file.size }));
          if (!answer.json) return stop("از پنل بیرون رفته‌اید. دوباره وارد شوید و «ادامه» را بزنید.", true);
          if (answer.json.code) return stop(answer.json.error);
          info = answer.json;
        }
        let offset = info.offset;
        while (offset < file.size) {
          show(offset, file.size);
          const answer = await call(step("chunk", info.key) + "?offset=" + offset, file.slice(offset, offset + Number(root.dataset.chunk)));
          if (!answer.json) return stop("از پنل بیرون رفته‌اید یا سرور جواب نمی‌دهد. دوباره وارد شوید و «ادامه» را بزنید.", true);
          if (answer.json.code && answer.json.offset === undefined) return stop(answer.json.error, true);
          offset = answer.json.offset;
          failures = 0;
        }
        show(offset, file.size);
        const done = await call(step("finish", info.key), "");
        if (!done.json || done.json.code) return stop(done.json?.error || "بررسی پایان فرستادن انجام نشد.", true);
        busy = false;
        line.textContent = "۱۰۰٪ رسید.";
        bar.value = 100;
        form.querySelector("[name=target]").value = info.key;
        form.hidden = false;
        document.getElementById("file_password").focus();
        return;
      } catch {
        if (++failures > 8) return stop("اینترنت وصل نیست. بعداً «ادامه» را بزنید؛ آنچه رسیده می‌ماند.", true);
        line.textContent = "منتظر اینترنت…";
        await sleep(Math.min(2 ** failures, 30));
        info = info && ((await call(step("state", info.key)).catch(() => null))?.json || info);
      }
    }
  }

  input.addEventListener("change", () => { if (input.files.length) send(input.files[0]); });
  again.addEventListener("click", () => { if (input.files.length) send(input.files[0]); });
  root.addEventListener("click", async event => {
    const key = event.target.dataset?.cancel;
    if (!key || busy) return;
    await call(step("cancel", key), "");
    location.reload();
  });
  addEventListener("beforeunload", event => { if (busy) event.preventDefault(); });
})();
