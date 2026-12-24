(() => {
  "use strict";

  // After a failed save, go to the first field with an error. It may be far down the page.
  const field = document.querySelector("[aria-invalid=true]");
  if (field) {
    field.focus({ preventScroll: true });
    field.scrollIntoView({ block: "center" });
  }

  // A double tap must not add a book twice.
  const button = document.querySelector("main form button[type=submit]");
  button.form.addEventListener("submit", () => {
    button.disabled = true;
  });
  // Coming back with the Back button can restore the page as it was.
  window.addEventListener("pageshow", () => {
    button.disabled = false;
  });
})();
