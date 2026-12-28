document.addEventListener("click", (event) => {
  const toggle = event.target.closest("[data-password-toggle]");
  if (!toggle) return;

  const input = toggle.parentElement.querySelector("input");
  if (!input) return;

  const showPassword = input.type === "password";
  input.type = showPassword ? "text" : "password";
  toggle.textContent = showPassword ? "Hide" : "Show";
  toggle.setAttribute(
    "aria-label",
    `${showPassword ? "Hide" : "Show"} ${input.labels[0]?.textContent.toLowerCase() || "password"}`,
  );
  toggle.setAttribute("aria-pressed", String(showPassword));
});
