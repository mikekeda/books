(() => {
  "use strict";

  const MAX_SIDE = 1600;

  // Shrinks a photo before the upload. This is quicker on mobile data and turns iPhone HEIC photos into JPEG.
  async function shrink(file) {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, MAX_SIDE / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.9));
    return new File([blob], "cover.jpg", { type: "image/jpeg" });
  }

  const form = document.getElementById("cover-form");
  const input = document.getElementById("photo");
  input.addEventListener("change", async () => {
    if (!input.files.length) return;
    document.getElementById("photo-label").textContent = "Saving the cover…";
    try {
      const files = new DataTransfer();
      files.items.add(await shrink(input.files[0]));
      input.files = files.files;
    } catch {
      // Send the original. The server explains it if it can't read the photo either.
    }
    form.submit();
  });

  // While details or the cover are missing because an online catalog was down, ask the server to try again.
  const { completeUrl } = form.dataset;
  if (completeUrl) {
    const csrfToken = form.querySelector("[name=csrfmiddlewaretoken]").value;
    fetch(completeUrl, { method: "POST", headers: { "X-CSRFToken": csrfToken }, keepalive: true }).catch(() => {});
  }

  // The user has this book now, so the page for adding books needn't remind of it any more.
  const { isbn } = document.querySelector(".book").dataset;
  const problems = JSON.parse(sessionStorage.getItem("problems") || "[]");
  sessionStorage.setItem("problems", JSON.stringify(problems.filter(([known]) => known !== isbn)));

  const removeForm = document.getElementById("remove-form");
  removeForm.addEventListener("submit", (event) => {
    if (!confirm(removeForm.dataset.confirm)) event.preventDefault();
  });

  // Coming back with the Back button can restore this page as it was during the upload.
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) location.reload();
  });
})();
