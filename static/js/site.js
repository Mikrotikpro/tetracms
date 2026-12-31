/* Copy buttons, captcha refresh, and a copy button on every command block of an article. The words come from the panel. */
const { textCopy, textCopied, textFailed } = document.currentScript.dataset;
document.querySelectorAll(".body pre").forEach((pre) => {
  const wrap = document.createElement("div"), button = document.createElement("button");
  wrap.className = "code"; button.type = "button"; button.textContent = textCopy; button.dataset.copy = pre.textContent;
  pre.replaceWith(wrap); wrap.append(button, pre);
});
document.addEventListener("click", async (event) => {
  const copy = event.target.closest("[data-copy]"), fresh = event.target.closest(".captcha-new");
  if (copy) {
    const label = copy.textContent;
    try { await navigator.clipboard.writeText(copy.dataset.copy); copy.textContent = textCopied; } catch { copy.textContent = copy.dataset.copy.length < 30 ? copy.dataset.copy : textFailed; }
    setTimeout(() => { copy.textContent = label; }, 2000);
  }
  if (fresh) {
    const box = fresh.closest(".captcha"), data = await (await fetch("/captcha/new/")).json();
    box.querySelector("img").src = data.image; box.querySelector("[type=hidden]").value = data.key; box.querySelector("[type=text]").value = "";
  }
});
