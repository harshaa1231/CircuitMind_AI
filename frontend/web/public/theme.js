// Applies the stored theme before first paint so there is no flash (loaded with the CSP nonce).
try {
  var t = localStorage.getItem("cm-theme");
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
} catch {
  /* storage unavailable: default theme */
}
