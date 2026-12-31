/* The question about statistics. The answer is a cookie with one word; only a page that is asked for with "yes" in it carries the tools. */
(() => {
  const ask = document.getElementById("ask"), open = document.querySelector(".ask-open"), { answer } = document.currentScript.dataset;
  const DAYS = 180, end = "; path=/; SameSite=Lax" + (location.protocol === "https:" ? "; Secure" : "");

  // What the tools have left, on this name and on the names above it.
  const forget = () => {
    const parts = location.hostname.split("."), hosts = ["", ...parts.slice(0, -1).map((_, i) => "; domain=" + parts.slice(i).join("."))];
    for (const name of document.cookie.split("; ").map((cookie) => cookie.split("=")[0]).filter((name) => /^_(ga|gid|gat|gcl|cl)/.test(name)))
      for (const host of hosts) document.cookie = name + "=; path=/; max-age=0" + host;
  };
  ask.addEventListener("click", ({ target }) => {
    if (target.tagName !== "BUTTON") return;
    document.cookie = "measure=" + target.value + "; max-age=" + DAYS * 86400 + end;
    ask.hidden = true;
    if (target.value === "no") forget();
    if (target.value !== (answer || "no") && document.cookie.includes("measure=")) location.reload();
  });
  open.hidden = false;
  open.addEventListener("click", () => { ask.hidden = false; ask.focus(); });

  if (answer === "no") forget(); // also what a page still wrote while it was being left
  // Whoever has told the browser "do not follow me", or lets it keep nothing, is not asked.
  else if (!answer && !navigator.globalPrivacyControl && navigator.cookieEnabled) ask.hidden = false;
})();
