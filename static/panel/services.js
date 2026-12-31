// Sending may take ten seconds: say so, and do not let a second click send twice.
document.querySelectorAll("button[data-wait]").forEach(button => {
  const words = button.textContent;
  button.form.addEventListener("submit", () => { button.textContent = button.dataset.wait; button.disabled = true; });
  addEventListener("pageshow", () => { button.textContent = words; button.disabled = false; });
});
document.querySelector("[data-focus]")?.focus();
