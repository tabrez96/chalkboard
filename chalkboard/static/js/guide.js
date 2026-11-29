const copyButton = document.getElementById("copy-link");
const status = document.getElementById("copy-status");
const url = window.location.origin + window.location.pathname;

function copyFallback(text) {
  const box = document.createElement("textarea");
  box.value = text;
  box.setAttribute("readonly", "");
  box.style.position = "fixed";
  box.style.opacity = "0";
  document.body.appendChild(box);
  try {
    box.select();
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    box.remove();
  }
}

copyButton.addEventListener("click", async () => {
  let copied;
  try {
    await navigator.clipboard.writeText(url);
    copied = true;
  } catch {
    // navigator.clipboard is missing on plain-http addresses
    copied = copyFallback(url);
  }
  const message = copied
    ? "Link copied"
    : "Couldn't copy. Use the address bar.";
  copyButton.textContent = message;
  status.textContent = message;
  setTimeout(() => {
    copyButton.textContent = "Copy link";
    status.textContent = "";
  }, 2000);
});

document
  .getElementById("print-guide")
  .addEventListener("click", () => window.print());
