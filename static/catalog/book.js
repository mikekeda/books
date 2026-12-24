(() => {
  "use strict";

  const { isbn, completeUrl } = document.querySelector(".book").dataset;
  const removeForm = document.getElementById("remove-form");

  // While details or the cover are missing because an online catalog was down, ask the server to try again.
  if (completeUrl) {
    const csrfToken = removeForm.querySelector("[name=csrfmiddlewaretoken]").value;
    fetch(completeUrl, { method: "POST", headers: { "X-CSRFToken": csrfToken }, keepalive: true }).catch(() => {});
  }

  // The user has this book now, so the page for adding books needn't remind of it any more.
  const problems = JSON.parse(sessionStorage.getItem("problems") || "[]");
  sessionStorage.setItem("problems", JSON.stringify(problems.filter(([known]) => known !== isbn)));

  removeForm.addEventListener("submit", (event) => {
    if (!confirm(removeForm.dataset.confirm)) event.preventDefault();
  });
})();
