/* Colour pickers with a live sample, and the name of a chosen picture. Without this file the form still works. */
document.querySelectorAll(".ui-pick input[type=file]").forEach((input) => input.addEventListener("change", () => {
  input.parentElement.querySelector(".ui-quiet").textContent = input.files[0]?.name || "هنوز انتخاب نشده";
}));
const sample = document.getElementById("sample");
if (sample) {
  const field = (name) => document.getElementById("id_" + name), HEX = /^#[0-9a-f]{6}$/i;
  const light = (colour) => [1, 3, 5].map((i) => parseInt(colour.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)).reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0);
  const contrast = (a, b) => { const [low, high] = [light(a), light(b)].sort((x, y) => x - y); return (high + .05) / (low + .05); };
  const show = () => {
    const [ink, ink2, paper, gold, orange] = ["ink", "ink2", "paper", "gold", "orange"].map((name) => field(name).value.trim());
    if (![ink, ink2, paper, gold, orange].every((colour) => HEX.test(colour))) return;
    const page = document.getElementById("page_sample"), dark = document.getElementById("dark_sample"), button = dark.querySelector(".look-button");
    page.style.cssText = `background:${paper};color:${ink}`;
    dark.style.cssText = `background:linear-gradient(to left,${ink} 50%,${ink2} 50%);color:${paper};border-bottom:4px solid ${orange}`;
    dark.querySelector("b").style.color = gold;
    button.style.cssText = `background:${gold};color:${contrast(gold, "#1a1202") >= 4.5 ? "#1a1202" : "#ffffff"}`;
    document.getElementById("verdict").textContent =
      light(ink) > light(paper) || contrast(ink, paper) < 4.5 || contrast(ink2, paper) < 4.5 ? "این رنگ‌ها خیلی به هم نزدیک‌اند و ذخیره نمی‌شوند."
        : contrast(gold, ink) < 3 || contrast(orange, ink) < 3 ? "رنگ دکمه‌ها یا خط‌ها در سربرگ تیره کم‌رنگ است؛ شاید بعضی‌ها نتوانند بخوانند." : "خوانا";
  };
  document.querySelectorAll("input[type=color]").forEach((picker) => {
    const text = document.getElementById(picker.dataset.for);
    picker.hidden = false;
    picker.disabled = text.disabled;
    picker.addEventListener("input", () => { text.value = picker.value; show(); });
    text.addEventListener("input", () => { if (HEX.test(text.value.trim())) picker.value = text.value.trim(); show(); });
  });
  sample.hidden = false;
  show();
}
