(() => {
  "use strict";

  const SCAN_INTERVAL_MS = 120;
  const MAX_FRAME_WIDTH = 1280;
  const MAX_PHOTO_SIDE = 2400;
  const SAME_BOOK_PAUSE_MS = 3000;

  const $ = (id) => document.getElementById(id);
  const { scanUrl, loginUrl, wasmUrl } = $("scanner").dataset;
  const csrfToken = document.querySelector("[name=csrfmiddlewaretoken]").value;
  const { BarcodeDetector, prepareZXingModule } = window.BarcodeDetectionAPI;

  // Serve the decoder ourselves. By default the library downloads it from a public CDN.
  prepareZXingModule({
    overrides: { locateFile: (path, prefix) => (path.endsWith(".wasm") ? wasmUrl : prefix + path) },
  });
  const detector = new BarcodeDetector({ formats: ["ean_13"] });

  const video = $("video");
  const frame = document.createElement("canvas");
  let stream = null;
  let session = 0; // Changes whenever something new starts, so that older scan loops end quietly.
  let resumeOnReturn = false;
  let completeQueue = Promise.resolve();
  let lastScan = { isbn: null, seenAt: 0 };
  const rows = new Map(); // The row of each ISBN in the list of scanned books.
  const undone = new Set(); // Removed again by the user, so the camera must not add them back.
  // Books that weren't added: {note, byHandUrl, canRetry} by ISBN. Kept while the user adds one of them by hand.
  const problems = new Map(JSON.parse(sessionStorage.getItem("problems") || "[]"));

  const setStatus = (text) => {
    $("status").textContent = text;
  };

  const isIsbn = (code) => /^97[89]\d{10}$/.test(code);

  const AIM = "Hold the barcode inside the box.";
  const NOT_AN_ISBN = "That's not the ISBN barcode. Look for one starting with 978 or 979.";

  // Sends a form to the server and returns its JSON answer.
  async function post(url, fields = {}) {
    const response = await fetch(url, {
      method: "POST",
      headers: { "X-CSRFToken": csrfToken },
      body: new URLSearchParams(fields),
    });
    if (response.redirected) {
      location.href = loginUrl; // The login has expired.
      return new Promise(() => {}); // Leave the page as it is until the login page opens.
    }
    return { ok: response.ok, data: await response.json() };
  }

  // ---- Camera ----

  const CAMERA_ERRORS = {
    NotAllowedError: "Camera access is off. Tap Start camera and allow it, or take a photo.",
    NotFoundError: "No camera was found. Take a photo or type the ISBN.",
    NotReadableError: "Another app is using the camera. Close it, or take a photo.",
  };

  function stopCamera() {
    session += 1;
    if (stream) stream.getTracks().forEach((track) => track.stop());
    stream = null;
    video.srcObject = null;
    $("viewfinder").hidden = true;
    $("stop").hidden = true;
    $("start").hidden = false;
  }

  async function startCamera() {
    stopCamera();
    if (!navigator.mediaDevices?.getUserMedia) {
      setStatus("Live scanning needs a secure (https) page. Take a photo or type the ISBN.");
      $("other-ways").open = true;
      return;
    }
    const mySession = session;
    setStatus("Starting the camera…");
    try {
      const newStream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1920 }, height: { ideal: 1080 } },
      });
      if (mySession !== session) {
        newStream.getTracks().forEach((track) => track.stop());
        return;
      }
      stream = newStream;
      video.srcObject = stream;
      $("viewfinder").hidden = false;
      $("start").hidden = true;
      $("stop").hidden = false;
      await video.play();
    } catch (error) {
      if (mySession !== session) return;
      stopCamera();
      setStatus(CAMERA_ERRORS[error.name] || `The camera didn't start (${error.name}). Take a photo instead.`);
      $("other-ways").open = true;
      return;
    }
    if (mySession !== session) return;
    setStatus(AIM);
    scanLoop(mySession);
  }

  // Copies the part of the video that is visible around the guide box. Smaller frames decode faster.
  function grabFrame() {
    const zoom = Math.max(video.clientWidth / video.videoWidth, video.clientHeight / video.videoHeight);
    const width = (video.clientWidth / zoom) * 0.9;
    const height = (video.clientHeight / zoom) * 0.9;
    const left = (video.videoWidth - width) / 2;
    const top = (video.videoHeight - height) / 2;
    const scale = Math.min(1, MAX_FRAME_WIDTH / width);
    frame.width = Math.round(width * scale);
    frame.height = Math.round(height * scale);
    const context = frame.getContext("2d", { willReadFrequently: true });
    context.drawImage(video, left, top, width, height, 0, 0, frame.width, frame.height);
    return frame;
  }

  // Keeps running after a book was read, so that a whole shelf can be scanned in one go.
  async function scanLoop(mySession) {
    let previous = null;
    while (mySession === session) {
      if (video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA && video.videoWidth) {
        let codes;
        try {
          codes = (await detector.detect(grabFrame())).map((barcode) => barcode.rawValue);
        } catch (error) {
          if (mySession !== session) return;
          stopCamera();
          setStatus(`The barcode reader didn't load (${error.message}). Type the ISBN instead.`);
          $("other-ways").open = true;
          return;
        }
        if (mySession !== session) return;
        const isbn = codes.find(isIsbn);
        const now = performance.now();
        if (isbn && isbn === lastScan.isbn && now - lastScan.seenAt < SAME_BOOK_PAUSE_MS) {
          lastScan.seenAt = now; // The same book is still in view.
        } else if (isbn && isbn === previous) {
          // Two equal reads in a row protect against a misread in a blurry frame.
          lastScan = { isbn, seenAt: now };
          previous = null;
          if (undone.has(isbn)) {
            setStatus("You removed that one. Tap Add again in the list if you want it back.");
          } else {
            flash();
            addByIsbn(isbn);
          }
        } else if (isbn) {
          previous = isbn;
        } else if (codes.length) {
          setStatus(NOT_AN_ISBN);
        }
      }
      await new Promise((resolve) => setTimeout(resolve, SCAN_INTERVAL_MS));
    }
  }

  function flash() {
    $("guide").classList.remove("hit");
    void $("guide").offsetWidth; // Restarts the animation.
    $("guide").classList.add("hit");
    setStatus("Barcode read. Ready for the next book.");
  }

  // ---- Photo ----

  async function readPhoto(file) {
    stopCamera();
    const mySession = session;
    setStatus("Reading the photo…");
    let codes;
    try {
      const bitmap = await createImageBitmap(file);
      const scale = Math.min(1, MAX_PHOTO_SIDE / Math.max(bitmap.width, bitmap.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(bitmap.width * scale);
      canvas.height = Math.round(bitmap.height * scale);
      canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      bitmap.close();
      codes = (await detector.detect(canvas)).map((barcode) => barcode.rawValue);
    } catch (error) {
      if (mySession === session) setStatus(`That photo couldn't be read (${error.message}). Type the ISBN instead.`);
      return;
    }
    if (mySession !== session) return;
    const isbn = codes.find(isIsbn);
    if (isbn) {
      setStatus("Barcode read.");
      addByIsbn(isbn);
    } else setStatus(codes.length ? NOT_AN_ISBN : "No barcode found. Move closer, avoid glare, or type the ISBN.");
  }

  // ---- The list of scanned books ----

  // Shows one scan. `link` and `action` are optional: {text, href} and {text, run}.
  function show(row, { title, note, state = "", cover = "", googleUrl = "", link = null, action = null }) {
    row.dataset.state = state;
    row.querySelector(".title").textContent = title;
    row.querySelector(".note").textContent = note;

    const image = row.querySelector("img");
    image.hidden = !cover;
    if (cover) image.src = cover;

    const google = row.querySelector(".google");
    google.hidden = !googleUrl;
    if (googleUrl) google.href = googleUrl;

    const anchor = row.querySelector(".link");
    anchor.hidden = !link;
    if (link) {
      anchor.textContent = link.text;
      anchor.setAttribute("aria-label", `${link.text}: ${title}`);
      anchor.href = link.href;
    }
    const button = row.querySelector(".act");
    button.hidden = !action;
    button.disabled = false;
    if (action) {
      button.textContent = action.text;
      button.setAttribute("aria-label", `${action.text}: ${title}`);
      button.onclick = async () => {
        button.disabled = true; // This also takes the focus away, so give it back for the next action.
        await action.run();
        if (row.isConnected && !button.hidden) button.focus({ preventScroll: true });
      };
    }
  }

  // Every ISBN has one row. Scanning it again moves the row to the top.
  function rowFor(isbn) {
    let row = rows.get(isbn);
    if (!row) {
      row = $("scan-row").content.firstElementChild.cloneNode(true);
      row.querySelector("img").addEventListener("error", ({ target }) => {
        target.hidden = true;
      });
      rows.set(isbn, row);
    }
    if ($("scans").firstElementChild !== row) $("scans").prepend(row);
    return row;
  }

  // Remembers that a book wasn't added, or with `problem` null that this is settled, and says so next to the camera.
  // The rows alone aren't enough: after a few more scans they are far down the page.
  function setProblem(isbn, problem) {
    if (problem) problems.set(isbn, problem);
    else problems.delete(isbn);
    sessionStorage.setItem("problems", JSON.stringify([...problems]));
    const text = `${problems.size} ${problems.size === 1 ? "book" : "books"} not added. See the red ones in the list.`;
    $("problems").hidden = !problems.size;
    if ($("problems").textContent !== text) $("problems").textContent = text;
  }

  function showProblem(row, isbn, problem) {
    setProblem(isbn, problem);
    const skip = () => {
      setProblem(isbn, null);
      row.remove();
      rows.delete(isbn);
    };
    show(row, {
      title: isbn,
      note: problem.note,
      state: "error",
      link: problem.byHandUrl ? { text: "Add by hand", href: problem.byHandUrl } : null,
      action: problem.canRetry ? { text: "Try again", run: () => addByIsbn(isbn) } : { text: "Skip", run: skip },
    });
  }

  async function addByIsbn(isbn) {
    const row = rowFor(isbn);
    if (["busy", "added", "check"].includes(row.dataset.state)) return; // Added a moment ago, with Undo still there.
    undone.delete(isbn);
    show(row, { title: isbn, note: "Looking it up…", state: "busy" });

    let answer;
    try {
      answer = await post(scanUrl, { isbn });
    } catch {
      showProblem(row, isbn, { note: "Not added: our server didn't answer.", canRetry: true });
      return;
    }
    const { ok, data } = answer;
    if (!ok) {
      // Only a typed ISBN can be wrong. Give it back for correction.
      setProblem(isbn, null);
      row.remove();
      rows.delete(isbn);
      $("typed-error").textContent = data.error;
      $("typed-error").hidden = false;
      if (!$("isbn").value) $("isbn").value = isbn;
      $("isbn").select();
      return;
    }
    // The server answers with 13 digits, also when the 10 digits of an older book were typed.
    if (data.isbn !== isbn) {
      setProblem(isbn, null);
      rows.get(data.isbn)?.remove();
      rows.delete(isbn);
      rows.set(data.isbn, row);
    }
    if (!data.book) {
      const canRetry = data.unavailable.length > 0;
      const reason = canRetry ? `${data.unavailable.join(" and ")} didn't answer` : "the online catalogs don't know this book";
      showProblem(row, data.isbn, { note: `Not added: ${reason}.`, byHandUrl: data.by_hand_url, canRetry });
    } else {
      setProblem(data.isbn, null);
      showBook(row, data);
    }
  }

  function showBook(row, { isbn, added, book }) {
    const common = { title: book.title, cover: book.cover, googleUrl: book.google_url };
    if (!added) {
      show(row, { ...common, note: "You already have it.", state: "owned", link: { text: "Open", href: book.url } });
      return;
    }
    if (book.complete_url) complete(book.complete_url);
    const addAgain = () => {
      setStatus(stream ? AIM : "");
      return addByIsbn(isbn);
    };
    const undo = async () => {
      try {
        const { ok } = await post(book.undo_url);
        if (!ok) throw new Error();
      } catch {
        show(row, { ...common, note: "Couldn't undo. It's still in your books.", state: "error", action: { text: "Try again", run: undo } });
        return;
      }
      undone.add(isbn);
      show(row, { ...common, note: "Removed.", action: { text: "Add again", run: addAgain } });
    };
    show(row, {
      ...common,
      note: book.warning ? `Added. ${book.warning}` : "Added.",
      state: book.warning ? "check" : "added",
      link: book.warning ? { text: "Check details", href: book.edit_url } : { text: "Open", href: book.url },
      action: { text: "Undo", run: undo },
    });
  }

  // Has the server get the cover and anything still missing, one book at a time, while the user carries on
  // scanning. If it fails, opening the book or the library tries again.
  function complete(url) {
    const request = () => fetch(url, { method: "POST", headers: { "X-CSRFToken": csrfToken }, keepalive: true });
    completeQueue = completeQueue.then(request).catch(() => {});
  }

  for (const [isbn, problem] of problems) showProblem(rowFor(isbn), isbn, problem);

  // ---- Events ----

  $("start").addEventListener("click", startCamera);
  $("stop").addEventListener("click", () => {
    stopCamera();
    setStatus("Camera stopped.");
  });
  $("photo").addEventListener("change", ({ target }) => {
    const [file] = target.files;
    if (file) readPhoto(file);
    target.value = ""; // So that choosing the same photo again still fires this event.
  });
  $("typed").addEventListener("submit", (event) => {
    event.preventDefault();
    $("typed-error").hidden = true;
    addByIsbn($("isbn").value.replace(/[\s-]/g, ""));
    $("isbn").value = ""; // Ready for the next one. USB barcode scanners type the number and press Enter.
    $("isbn").focus();
  });

  // Holding a book up to a computer's camera is awkward, so typing comes first there.
  if (matchMedia("(pointer: fine)").matches) {
    setStatus("Type the ISBN from the back cover and press Enter. A USB barcode scanner works too.");
    $("viewfinder").before($("status"), $("typed"));
    $("start").classList.remove("primary");
    $("typed").querySelector("button").classList.add("primary");
    $("start").textContent = "Use this computer's camera";
    $("other-ways").querySelector("summary").textContent = "No ISBN, or it isn't found?";
    $("isbn").focus();
  }

  // iOS freezes the camera of a page in the background, so release it and start again on return.
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      resumeOnReturn = Boolean(stream);
      if (stream) stopCamera();
    } else if (resumeOnReturn) {
      resumeOnReturn = false;
      startCamera();
    }
  });
})();
