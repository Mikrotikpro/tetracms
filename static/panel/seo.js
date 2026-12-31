/* Live search preview and a plain checklist beside the SEO fields. Advice only: nothing here blocks saving. */
addEventListener("DOMContentLoaded", () => {
  const set = document.querySelector("fieldset.seo-box");
  if (!set) return;
  const brand = document.getElementById("id_seo_title")?.dataset.brand || "", suffix = brand ? " | " + brand : "";
  const val = (n) => (document.getElementById("id_" + n)?.value || "").trim();
  const norm = (t) => t.toLowerCase().replace(/ي/g, "ی").replace(/ك/g, "ک").replace(/[\u200c\s]+/g, " ").trim();
  const fa = (n) => n.toLocaleString("fa");
  const box = document.createElement("div");
  box.className = "seo";
  box.innerHTML = '<h3>در گوگل تقریباً این‌طور دیده می‌شود</h3><div class="g"><u></u><b></b><span></span></div><ul></ul><p class="score" role="status"></p>';
  set.append(box);
  const cut = (t, n) => (t.length > n ? t.slice(0, n) + "…" : t);
  const run = () => {
    const doc = new DOMParser().parseFromString(val("body") || val("description"), "text/html"), text = doc.body.textContent.replace(/\s+/g, " ").trim();
    const title = val("seo_title") || val("title"), desc = val("seo_description") || val("summary") || text, key = norm(val("focus_keyword"));
    const words = text ? text.split(" ").length : 0, has = (t) => key && norm(t).includes(key), heads = [...doc.querySelectorAll("h2,h3")], imgs = [...doc.images];
    box.querySelector("u").textContent = location.host + "/" + val("slug") + "/";
    box.querySelector("b").textContent = cut(title, 60) + suffix;
    box.querySelector("span").textContent = cut(desc, 158);
    const checks = [
      [title.length >= 20 && (title + suffix).length <= 60, `طول عنوان با نام سایت: ${fa((title + suffix).length)} حرف (تا ۶۰ خوب است، خود عنوان دست‌کم ۲۰)`],
      [val("seo_description").length >= 80 && val("seo_description").length <= 160, `توضیح گوگل: ${fa(val("seo_description").length)} حرف (۸۰ تا ۱۶۰ خوب است)`],
      [!!key, "کلمهٔ اصلی نوشته شده", "کلمهٔ اصلی را بنویسید"],
      [has(title), "کلمهٔ اصلی در عنوان هست", "کلمهٔ اصلی را در عنوان بیاورید"],
      [has(val("seo_description")), "کلمهٔ اصلی در توضیح گوگل هست", "کلمهٔ اصلی را در توضیح گوگل بیاورید"],
      [has(text.split(" ").slice(0, 100).join(" ")), "کلمهٔ اصلی در شروع متن هست", "کلمهٔ اصلی را در شروع متن بیاورید"],
      [heads.some((h) => has(h.textContent)), "کلمهٔ اصلی دست‌کم در یک تیتر هست", "کلمهٔ اصلی را دست‌کم در یک تیتر بیاورید"],
      [heads.length >= 2, `تیترهای داخل متن: ${fa(heads.length)} (دست‌کم ۲)`],
      [words >= 300, `طول متن: ${fa(words)} کلمه (بیشتر از ۳۰۰)`],
      [imgs.every((i) => i.alt.trim()), "همهٔ عکس‌ها توضیح دارند", "برای هر عکس داخل متن توضیح بنویسید"],
      [[...doc.querySelectorAll("a[href]")].some((a) => /^\/(?!\/)/.test(a.getAttribute("href")) || a.host === location.host && /^https?:/.test(a.getAttribute("href"))), "به صفحهٔ دیگری از سایت لینک داده", "دست‌کم به یک صفحهٔ دیگر سایت لینک بدهید"],
      [!document.getElementById("id_noindex")?.checked, "از گوگل پنهان نیست", "از گوگل پنهان است؛ اگر نمی‌خواهید، «در گوگل نشان داده نشود» را بردارید"],
    ];
    box.querySelector("ul").replaceChildren(...checks.map(([ok, t, todo]) => { const li = document.createElement("li"); li.textContent = ok ? t : todo || t; if (ok) li.className = "ok"; return li; }));
    box.querySelector(".score").textContent = `${fa(checks.filter((c) => c[0]).length)} از ${fa(checks.length)} مورد کامل است`;
  };
  document.addEventListener("input", run); document.addEventListener("change", run); document.addEventListener("editor-change", run); run();
});
