/* On a phone each row of a list is a card; this gives every cell, and every field in it, the name of its column. */
document.querySelectorAll("#result_list, .tabular table").forEach(table => {
  if (!table.tHead) return;
  const titles = [...table.tHead.rows[0].cells].flatMap(cell => Array(cell.colSpan).fill((cell.querySelector(".text") || cell).textContent.trim()));
  table.querySelectorAll("tbody tr").forEach(row => [...row.cells].forEach((cell, i) => {
    if (!titles[i]) return;
    cell.dataset.label = titles[i];
    cell.querySelectorAll("input, select, textarea").forEach(field => { if (!field.labels?.length) field.setAttribute("aria-label", titles[i]); });
  }));
});
/* A date is typed in the Gregorian calendar: its two parts and Django's small icons get a name, and the Persian date stands below. */
addEventListener("load", () => {
  document.querySelectorAll("p.datetime").forEach(box => {
    const day = box.querySelector(".vDateField"), time = box.querySelector(".vTimeField");
    if (!day || !time) return;
    const title = (box.closest("fieldset.flex-container, .form-row")?.querySelector("legend, label")?.textContent || "").replace(/:\s*$/, "").trim();
    day.setAttribute("aria-label", `${title}: تاریخ میلادی، مثل 2026-12-25`);
    time.setAttribute("aria-label", `${title}: ساعت، مثل 09:30`);
    const note = document.createElement("p"), written = new Intl.DateTimeFormat("fa-IR-u-ca-persian", { dateStyle: "full", timeZone: "UTC" });
    // Browsers put the year first, so the parts are set in the order people read.
    const persian = date => { const part = Object.fromEntries(written.formatToParts(date).map(p => [p.type, p.value])); return `${part.weekday}، ${part.day} ${part.month} ${part.year}`; };
    note.className = "help";
    note.setAttribute("role", "status");
    box.after(note);
    const show = () => {
      const date = /^\d{4}-\d{2}-\d{2}$/.test(day.value.trim()) ? new Date(day.value.trim() + "T00:00Z") : NaN;
      note.textContent = isNaN(date) ? "تاریخ را میلادی بنویسید؛ معادل شمسی‌اش همین‌جا می‌آید." : `به تقویم ایران: ${persian(date)}`;
    };
    // The calendar writes into the field without an event, but puts the focus there.
    ["input", "change", "focusin"].forEach(name => box.addEventListener(name, show));
    show();
  });
  document.querySelectorAll("a[id^=calendarlink]").forEach(link => link.setAttribute("aria-label", "انتخاب تاریخ از تقویم"));
  document.querySelectorAll("a[id^=clocklink]").forEach(link => link.setAttribute("aria-label", "انتخاب ساعت"));
});
