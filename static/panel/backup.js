/* The answer to the right password is a file, so the page stays as it is. The error of the try before must not stay with it. */
document.getElementById("download")?.addEventListener("submit", event => {
  const password = event.target.querySelector("[type=password]");
  document.getElementById("failed")?.remove();
  password.removeAttribute("aria-invalid");
  password.setAttribute("aria-describedby", "password_help");
  document.getElementById("sent").hidden = false;
  setTimeout(() => { password.value = ""; }); // after it has been sent
});
