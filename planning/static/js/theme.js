(function () {
  const STORAGE_KEY = "medicalui_theme";
  const DEFAULT_THEME = "dark";

  function getButton() {
    return document.getElementById("themeToggle");
  }

  function setButtonLabel(theme) {
    const btn = getButton();
    if (!btn) return;

    if (theme === "light") {
      btn.textContent = "☀️ Mode clair";
      btn.setAttribute("aria-label", "Basculer vers le mode sombre");
      btn.setAttribute("title", "Basculer vers le mode sombre");
    } else {
      btn.textContent = "🌙 Mode sombre";
      btn.setAttribute("aria-label", "Basculer vers le mode clair");
      btn.setAttribute("title", "Basculer vers le mode clair");
    }
  }

  function applyTheme(theme) {
    const normalized = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", normalized);
    setButtonLabel(normalized);
  }

  function getSavedTheme() {
    try {
      return localStorage.getItem(STORAGE_KEY) || DEFAULT_THEME;
    } catch (e) {
      return DEFAULT_THEME;
    }
  }

  function saveTheme(theme) {
    try {
      localStorage.setItem(STORAGE_KEY, theme);
    } catch (e) {}
  }

  function emitThemeChanged(theme) {
    document.dispatchEvent(
      new CustomEvent("medicalui:theme-changed", {
        detail: { theme }
      })
    );
  }

  function toggleTheme() {
    const current = document.documentElement.getAttribute("data-theme") || DEFAULT_THEME;
    const next = current === "dark" ? "light" : "dark";
    saveTheme(next);
    applyTheme(next);
    emitThemeChanged(next);
  }

  applyTheme(getSavedTheme());

  document.addEventListener("DOMContentLoaded", () => {
    const btn = getButton();
    setButtonLabel(document.documentElement.getAttribute("data-theme") || DEFAULT_THEME);

    if (btn) {
      btn.removeEventListener("click", toggleTheme);
      btn.addEventListener("click", toggleTheme);
    }
  });
})();