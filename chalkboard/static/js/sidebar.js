(function () {
  var sidebar = document.querySelector(".sidebar");
  var button = sidebar && sidebar.querySelector(".menu-btn");
  if (!button) return;

  // Marks the sidebar as scripted; only then does the phone CSS hide the menu.
  sidebar.setAttribute("data-menu", "closed");

  function set(open) {
    sidebar.setAttribute("data-menu", open ? "open" : "closed");
    button.setAttribute("aria-expanded", open ? "true" : "false");
    button.setAttribute("aria-label", open ? "Close menu" : "Open menu");
  }

  button.addEventListener("click", function () {
    set(sidebar.getAttribute("data-menu") !== "open");
  });

  document.addEventListener("keydown", function (event) {
    if (
      event.key === "Escape" &&
      sidebar.getAttribute("data-menu") === "open"
    ) {
      set(false);
      button.focus();
    }
  });
})();
