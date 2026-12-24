// For the library and for the page of a single book.
(() => {
  "use strict";

  const MAX_BOOKS_PER_VISIT = 10;

  function showTitleInstead(image) {
    const box = document.createElement("span");
    box.className = "no-cover";
    box.setAttribute("aria-hidden", "true");
    box.textContent = image.dataset.title;
    image.replaceWith(box);
  }

  const images = [...document.querySelectorAll(".grid img")];
  for (const image of images) {
    // An image that failed before this script ran is complete, but has no size.
    if (image.complete && !image.naturalWidth && image.currentSrc) showTitleInstead(image);
    else image.addEventListener("error", () => showTitleInstead(image));
  }

  const sort = document.getElementById("sort");
  if (sort) sort.addEventListener("change", () => sort.form.requestSubmit());

  document.getElementById("remove-form")?.addEventListener("submit", (event) => {
    if (!confirm(event.target.dataset.confirm)) event.preventDefault();
  });

  // Ask the server to complete books that an online catalog had no answer or cover for, one at a time. Stop at the
  // first one that fails, because the catalog is probably still down. The random order makes sure that one hopeless
  // book doesn't always block the others.
  async function completeBooks() {
    const csrfToken = document.querySelector("[name=csrfmiddlewaretoken]").value;
    const urls = [...document.querySelectorAll("[data-complete-url]")].map((item) => item.dataset.completeUrl);
    urls.sort(() => Math.random() - 0.5);
    for (const url of urls.slice(0, MAX_BOOKS_PER_VISIT)) {
      const response = await fetch(url, { method: "POST", headers: { "X-CSRFToken": csrfToken } });
      if (!response.ok || !(await response.json()).complete) return;
    }
  }
  completeBooks().catch(() => {});
})();
