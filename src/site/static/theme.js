// Runs before the page is drawn, so that it never flashes in the wrong mode
"use strict";
(() => {
  const KEY = "arta_theme";
  const device = matchMedia("(prefers-color-scheme: dark)");
  let chosen = null;
  try {
    chosen = localStorage.getItem(KEY);
  } catch {
    // Without storage it follows the device
  }
  const theme = {
    get automatic() {
      return chosen !== "dark" && chosen !== "light";
    },
    get dark() {
      return this.automatic ? device.matches : chosen === "dark";
    },
    choose(value) {
      chosen = value;
      try {
        if (value) localStorage.setItem(KEY, value);
        else localStorage.removeItem(KEY);
      } catch {
        // It holds until the page closes
      }
      this.apply();
    },
    apply() {
      document.documentElement.dataset.theme = this.dark ? "dark" : "light";
      document.dispatchEvent(new Event("theme"));
    },
  };
  device.addEventListener("change", () => theme.apply());
  theme.apply();
  window.artaTheme = theme;
})();
