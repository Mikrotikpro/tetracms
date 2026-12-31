/* Copy buttons, and the picture library: a description for each chosen file, sent one by one because the server takes 6 MB at a time. */
addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-copy]").forEach((button) => {
    const field = document.getElementById(button.dataset.copy);
    button.hidden = false;
    button.addEventListener("click", async () => {
      field.select();
      try { await navigator.clipboard.writeText(field.value); } catch { document.execCommand("copy"); }
      button.parentElement.querySelector("[role=status]").textContent = "کپی شد.";
    });
  });

  const form = document.querySelector("[data-upload-many]");
  if (!form) return;
  const input = form.querySelector("input[type=file]"), zone = form.querySelector(".ui-drop"), list = form.querySelector("[data-chosen]");
  const status = form.querySelector("[role=status]"), send = form.querySelector("button"), fa = (n) => n.toLocaleString("fa");
  let chosen = [], busy = false;
  const add = (files) => {
    if (busy) return;
    for (const file of files) {
      const id = "title-" + Math.random().toString(36).slice(2), box = document.createElement("div");
      box.className = "ui-field content-chosen";
      const label = document.createElement("label"), name = document.createElement("span"), text = document.createElement("input"), error = document.createElement("p");
      label.htmlFor = text.id = id;
      name.className = "ui-ltr"; name.textContent = file.name;
      label.append("توضیح عکس برای نابیناها و گوگل: ", name);
      text.type = "text"; text.maxLength = 150; text.placeholder = "در عکس چه دیده می‌شود؟";
      error.className = "ui-error"; error.id = id + "-error"; error.hidden = true;
      box.append(label, text, error);
      list.append(box);
      chosen.push({ file, box, text, error });
    }
    status.textContent = chosen.length ? `${fa(chosen.length)} عکس آمادهٔ افزودن است.` : "";
  };
  input.addEventListener("change", () => { add(input.files); input.value = ""; });
  for (const name of ["dragenter", "dragover"]) zone.addEventListener(name, (e) => { e.preventDefault(); zone.classList.add("is-over"); });
  for (const name of ["dragleave", "drop"]) zone.addEventListener(name, () => zone.classList.remove("is-over"));
  zone.addEventListener("drop", (e) => { e.preventDefault(); add(e.dataTransfer.files); });
  addEventListener("beforeunload", (e) => { if (busy) e.preventDefault(); });

  const one = async (item) => {
    if (item.file.size > 5 * 1024 * 1024) return "حجم عکس باید کمتر از ۵ مگابایت باشد.";
    const data = new FormData();
    data.append("images", item.file); data.append("titles", item.text.value);
    try {
      const answer = await fetch(form.action, { method: "POST", body: data, headers: { Accept: "application/json", "X-CSRFToken": form.querySelector("[name=csrfmiddlewaretoken]").value } });
      if (answer.status === 429) { await new Promise((done) => setTimeout(done, 3000)); return one(item); }
      const result = await answer.json();
      return result.errors[0]?.text || "";
    } catch { return "فرستاده نشد. اینترنت را ببینید و دوباره بزنید."; }
  };
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (busy) return;
    if (!chosen.length) { status.textContent = "هنوز عکسی انتخاب نکرده‌اید."; return; }
    busy = send.disabled = true;
    const left = [];
    let done = 0;
    for (const [i, item] of chosen.entries()) {
      status.textContent = `در حال فرستادن عکس ${fa(i + 1)} از ${fa(chosen.length)}…`;
      const problem = await one(item);
      if (problem) {
        item.error.textContent = problem; item.error.hidden = false;
        item.text.setAttribute("aria-describedby", item.error.id);
        left.push(item);
      } else { item.box.remove(); done += 1; }
    }
    busy = send.disabled = false;
    if (!left.length) { location.href = location.pathname; return; }
    chosen = left;
    status.textContent = `${fa(done)} عکس اضافه شد، ${fa(left.length)} عکس نه. دلیلش زیر هر عکس نوشته شده.`;
  });
});
