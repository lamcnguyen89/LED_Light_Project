"use strict";

const gallery = document.querySelector("#gallery");
const message = document.querySelector("#message");
const uploadForm = document.querySelector("#upload-form");
const uploadButton = document.querySelector("#upload-button");
const dialog = document.querySelector("#delete-dialog");
const confirmDelete = document.querySelector("#confirm-delete");
const csrfToken = document.querySelector('meta[name="csrf-token"]').content;
let pendingDelete = null;
let revision = null;
let refreshing = false;
let mutating = false;

function showMessage(text, error = false) {
  message.textContent = text;
  message.classList.toggle("error", error);
  message.hidden = false;
}

async function api(url, options = {}) {
  const response = await fetch(url, {
    ...options, headers: { "X-CSRF-Token": csrfToken, ...options.headers }
  });
  if (response.status === 401) {
    window.location.assign("/");
    throw new Error("Your session has ended. Enter the password again.");
  }
  let result;
  try { result = await response.json(); }
  catch { throw new Error("The server did not return a valid response. Try refreshing."); }
  if (!response.ok && !result.errors) {
    throw new Error(result.error || "The request failed.");
  }
  return result;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function fileSize(bytes) {
  return bytes < 1024 * 1024 ? (bytes / 1024).toFixed(1) + " KiB" :
    (bytes / (1024 * 1024)).toFixed(1) + " MiB";
}

function renderFiles(files) {
  gallery.replaceChildren();
  document.querySelector("#count").textContent = files.length;
  document.querySelector("#empty").hidden = files.length > 0;
  for (const file of files) {
    const card = element("article", "card");
    const preview = element("div", "preview");
    const previewUrl = "/preview/" + encodeURIComponent(file.name) + "?v=" + file.modified;
    if (file.error) {
      preview.append(element("p", "preview-error", "Preview unavailable"));
    } else {
      const image = element(file.video ? "video" : "img");
      if (file.video) { image.controls = true; image.preload = "metadata"; }
      image.src = previewUrl;
      image.alt = file.name;
      image.loading = "lazy";
      image.addEventListener("error", () => {
        preview.replaceChildren(element("p", "preview-error", "Preview unavailable"));
      }, { once: true });
      preview.append(image);
    }
    const body = element("div", "card-body");
    body.append(element("h3", "filename", file.name));
    const dimensions = file.video ? "Video" : file.error ? "Unreadable image" : file.width + " × " + file.height +
      (file.frames > 1 ? " · " + file.frames + " frames" : "");
    body.append(element("p", "file-meta", dimensions + " · " + fileSize(file.size)));
    body.append(element("p", "playback-status", file.paused ? "Paused on LED panel" : "Active on LED panel"));
    const bottom = element("div", "card-bottom");
    const matrixGroup = element("div");
    if (!file.error && !file.video) {
      const matrix = element("img", "matrix");
      matrix.src = previewUrl + "&matrix=1";
      matrix.alt = "20 by 15 matrix preview of " + file.name;
      matrix.loading = "lazy";
      matrixGroup.append(matrix, element("p", "matrix-label", "MATRIX · FIRST FRAME"));
    }
    const button = element("button", "delete-button", "Delete");
    button.type = "button";
    button.setAttribute("aria-label", "Delete " + file.name);
    button.addEventListener("click", () => {
      if (mutating) return;
      pendingDelete = file.name;
      document.querySelector("#delete-description").textContent = file.name;
      dialog.showModal();
      document.querySelector("#cancel-delete").focus();
    });
    const pause = element("button", "secondary pause-button", file.paused ? "Unpause" : "Pause");
    pause.type = "button";
    pause.setAttribute("aria-label", (file.paused ? "Unpause " : "Pause ") + file.name);
    pause.addEventListener("click", async () => {
      if (mutating) return;
      mutating = true;
      pause.disabled = true;
      try {
        await api("/api/files/" + encodeURIComponent(file.name) + "/pause", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ paused: !file.paused })
        });
        showMessage((file.paused ? "Unpaused " : "Paused ") + file.name + " on the LED panel.");
      } catch (error) {
        showMessage(error.message, true);
      } finally {
        mutating = false;
        pause.disabled = false;
        await refresh(true);
      }
    });
    const actions = element("div", "card-actions");
    actions.append(pause, button);
    bottom.append(matrixGroup, actions);
    body.append(bottom);
    card.append(preview, body);
    gallery.append(card);
  }
}

async function refresh(force = false) {
  if (refreshing || mutating) return;
  refreshing = true;
  try {
    const result = await api("/api/files");
    const nextRevision = JSON.stringify(result.files);
    if (force || nextRevision !== revision) {
      renderFiles(result.files);
      revision = nextRevision;
    }
  } catch (error) {
    showMessage(error.message, true);
  } finally {
    refreshing = false;
    document.querySelector("#loading").hidden = true;
  }
}

uploadForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (mutating) return;
  mutating = true;
  uploadButton.disabled = true;
  uploadButton.textContent = "Uploading…";
  try {
    const result = await api("/api/upload", { method: "POST", body: new FormData(uploadForm) });
    const lines = [];
    if (result.saved.length) lines.push("Added: " + result.saved.join(", "));
    for (const error of result.errors) lines.push(error.name + ": " + error.error);
    showMessage(lines.join("\n"), result.errors.length > 0);
    if (result.saved.length) uploadForm.reset();
  } catch (error) {
    showMessage(error.message, true);
  } finally {
    mutating = false;
    uploadButton.disabled = false;
    uploadButton.textContent = "Upload files";
    await refresh(true);
  }
});

document.querySelector("#cancel-delete").addEventListener("click", () => dialog.close());
dialog.addEventListener("close", () => { pendingDelete = null; });
confirmDelete.addEventListener("click", async () => {
  if (!pendingDelete || mutating) return;
  const name = pendingDelete;
  mutating = true;
  confirmDelete.disabled = true;
  try {
    await api("/api/files/" + encodeURIComponent(name), { method: "DELETE" });
    dialog.close();
    showMessage("Deleted " + name + ".");
  } catch (error) {
    showMessage(error.message, true);
    dialog.close();
  } finally {
    mutating = false;
    confirmDelete.disabled = false;
    await refresh(true);
  }
});
document.querySelector("#refresh").addEventListener("click", () => refresh(true));
refresh();
setInterval(() => {
  if (!document.hidden && !dialog.open) refresh();
}, 5000);

function setupLiveSlider(id, field, toPercent) {
  const slider = document.getElementById(id);
  const output = document.getElementById(id + "-value");
  const status = document.getElementById(id + "-status");
  const url = "/api/" + id;
  let queuedValue = null;
  let savedValue = null;
  let sending = false;
  let timer = null;

  function showValue() {
    output.value = toPercent(Number(slider.value)) + "%";
    slider.setAttribute("aria-valuetext", output.value);
  }

  async function sendValue() {
    if (sending || queuedValue === null) return;
    const value = queuedValue;
    queuedValue = null;
    if (value === savedValue) {
      status.textContent = "";
      return;
    }
    sending = true;
    try {
      await api(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ [field]: value })
      });
      savedValue = value;
      status.textContent = "";
    } catch (error) {
      // The server may have saved the value even if the response was lost.
      savedValue = null;
      status.textContent = error.message;
    } finally {
      sending = false;
      if (queuedValue !== null) scheduleSend();
    }
  }

  function scheduleSend() {
    if (sending || timer !== null) return;
    timer = setTimeout(() => {
      timer = null;
      sendValue();
    }, 50);
  }

  function queueValue() {
    showValue();
    queuedValue = Number(slider.value);
  }

  slider.addEventListener("input", () => {
    queueValue();
    scheduleSend();
  });
  slider.addEventListener("change", () => {
    clearTimeout(timer);
    timer = null;
    queueValue();
    sendValue();
  });

  async function loadValue() {
    try {
      const result = await api(url);
      savedValue = result[field];
      slider.value = savedValue;
      showValue();
      slider.disabled = false;
      status.textContent = "";
    } catch (error) {
      status.textContent = error.message;
    }
  }
  loadValue();
}

setupLiveSlider("animation-speed", "animation_speed", value => value);
setupLiveSlider("brightness", "brightness", value => Math.round(value / 255 * 100));

const invertColors = document.querySelector("#invert-colors");
const invertStatus = document.querySelector("#invert-colors-status");
const invertUrl = "/api/invert-colors";

invertColors.addEventListener("change", async () => {
  const checked = invertColors.checked;
  invertColors.disabled = true;
  invertStatus.textContent = "Saving color inversion…";
  try {
    const result = await api(invertUrl, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ invert_colors: checked })
    });
    invertColors.checked = result.invert_colors;
    invertStatus.textContent = "";
  } catch (error) {
    invertColors.checked = !checked;
    try {
      const result = await api(invertUrl);
      invertColors.checked = result.invert_colors;
    } catch {
      // Keep the last known value if the current state cannot be read.
    }
    invertStatus.textContent = error.message;
  } finally {
    invertColors.disabled = false;
  }
});

async function loadInvertColors() {
  try {
    const result = await api(invertUrl);
    invertColors.checked = result.invert_colors;
    invertColors.disabled = false;
    invertStatus.textContent = "";
  } catch (error) {
    invertStatus.textContent = error.message;
  }
}
loadInvertColors();

const durationForm = document.querySelector("#duration-form");
const durationInput = document.querySelector("#display-seconds");
const durationSave = document.querySelector("#duration-save");
const durationStatus = document.querySelector("#duration-status");

durationForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (durationSave.disabled || !durationForm.reportValidity()) return;
  durationSave.disabled = true;
  durationInput.disabled = true;
  durationStatus.textContent = "Saving duration...";
  try {
    const result = await api("/api/display-seconds", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ display_seconds: Number(durationInput.value) })
    });
    durationInput.value = result.display_seconds;
    durationStatus.textContent = "Duration saved. Applies to the next image or animation.";
  } catch (error) {
    durationStatus.textContent = error.message;
  } finally {
    durationSave.disabled = false;
    durationInput.disabled = false;
  }
});

async function loadDuration() {
  try {
    const result = await api("/api/display-seconds");
    durationInput.value = result.display_seconds;
    durationInput.disabled = false;
    durationSave.disabled = false;
    durationStatus.textContent = "1 to 86400 seconds per image or animation. Applies to the next item.";
  } catch (error) {
    durationStatus.textContent = error.message;
  }
}
loadDuration();
