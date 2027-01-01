/* The browser asks the site itself what the web server adds to an answer: the program cannot see that from inside. */
for (const place of document.querySelectorAll("[data-check]")) {
  fetch(place.dataset.url, { cache: "no-store" }).then((answer) => {
    if (!answer.ok) return;
    if (place.dataset.check === "compression") {
      const way = answer.headers.get("Content-Encoding");
      place.textContent = way ? "روشن (" + way + ")" : "خاموش؛ در وب‌سرور gzip را روشن کنید";
    } else {
      const age = /max-age=(\d+)/.exec(answer.headers.get("Cache-Control") || "");
      place.textContent = age && Number(age[1]) >= 86400 ? "روشن" : "خاموش یا کوتاه‌تر از یک روز";
    }
  }).catch(() => {});
}
