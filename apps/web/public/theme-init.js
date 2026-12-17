(function () {
  var saved = localStorage.getItem("ragent-theme") || "system";
  var prefersDark =
    window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  var isDark = saved === "dark" || (saved !== "light" && prefersDark);
  if (isDark) {
    document.documentElement.classList.add("dark");
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", "#09090c");
  }
  if (localStorage.getItem("ragent-density") === "compact") {
    document.documentElement.dataset.density = "compact";
  }
})();
