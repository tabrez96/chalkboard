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

(function () {
  var shell = document.querySelector(".shell");
  var form = document.querySelector(".sidebar-collapse");
  if (!shell || !form) return;
  var input = form.querySelector('input[name="collapsed"]');
  var button = form.querySelector("button");
  var saving = Promise.resolve();

  function show(collapsed) {
    var label = collapsed ? "Expand sidebar" : "Collapse sidebar";
    shell.classList.toggle("is-collapsed", collapsed);
    button.setAttribute("aria-expanded", collapsed ? "false" : "true");
    button.setAttribute("aria-label", label);
    button.setAttribute("data-tip", label);
    // The hidden value is always the state the next click asks for.
    input.value = collapsed ? "0" : "1";
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    var data = new FormData(form);
    var collapsed = input.value === "1";
    show(collapsed);
    // Saves go out one at a time, in click order, so the last click is the one kept.
    saving = saving
      .then(function () {
        return fetch(form.action, {
          method: "POST",
          body: data,
          credentials: "same-origin",
          headers: { "X-Requested-With": "fetch" },
        });
      })
      .then(function (response) {
        if (response.status !== 204) throw new Error("not saved");
      })
      .catch(function () {
        // Not saved (signed out, expired token, offline): fall back to the plain form post.
        input.value = collapsed ? "1" : "0";
        form.submit();
      });
  });
})();
