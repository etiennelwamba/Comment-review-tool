"use strict";

const $ = id => document.getElementById(id);
const providerNames = { openai: "OpenAI", claude: "Claude" };
const modeHelp = {
  auto: "Includes built-in comments and comment columns. AI finds additional feedback in paragraphs and text cells.",
  all: "Includes unlabeled paragraphs and text cells as individual comments, even when they read as background.",
  marked: "Includes Word comments, Excel notes and threaded comments, and entries in recognized comment columns.",
};
const decisions = new Map();
const drafts = new Map();
const settingsByProvider = new Map();
const extractedByFile = new WeakMap();
const radioButtons = [...document.querySelectorAll('input[name="decision"]')];
const labels = {
  respond: ["Your response", "Write the response to this comment…"],
  skip: ["Optional note", "Add a note about why you skipped this comment…"],
  insert: ["Proposed edit", "Write the text you want to propose for the report…"],
  default: ["Response or comment", "Write your response, note, or proposed edit…"],
};
let files = [];
let comments = [];
let topics = new Map();
let commentIndex = 0;
let processing = false;
let loadingModels = false;
let currentProvider = $("provider").value;
let reviewSettings;

function countText(count, singular, plural = `${singular}s`) {
  return `${count} ${count === 1 ? singular : plural}`;
}

function element(tag, content, className) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.textContent = content;
  return node;
}

function errorMessage(id, message = "") {
  $(id).textContent = message;
  $(id).hidden = !message;
}

async function request(path, data, type = "application/json") {
  let response;
  try {
    response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": type },
      body: type === "application/json" ? JSON.stringify(data) : data,
    });
  } catch {
    throw new Error("The browser lost its connection to Comment Reviewer. Check that Reviewer.py is still running and retry.");
  }
  if (!response.ok) {
    let message = "The local app could not complete the request. Try again.";
    if (response.headers.get("Content-Type")?.includes("application/json")) {
      message = (await response.json()).error || message;
    }
    throw new Error(message);
  }
  return response;
}

function showScreen(name) {
  let completed = true;
  for (const stage of ["import", "review", "report"]) {
    const active = stage === name;
    $(`${stage}-screen`).hidden = !active;
    const stageItem = $(`stage-${stage}`);
    stageItem.classList.toggle("done", completed && !active);
    if (active) {
      stageItem.setAttribute("aria-current", "step");
      completed = false;
    } else {
      stageItem.removeAttribute("aria-current");
    }
  }
  window.scrollTo(0, 0);
  $(`${name}-title`).focus({ preventScroll: true });
}

function renderFiles() {
  const list = $("file-list");
  list.hidden = !files.length;
  list.replaceChildren(...files.map((file, index) => {
    const row = document.createElement("li");
    const size = file.size >= 1024 ** 2 ? `${(file.size / 1024 ** 2).toFixed(1)} MB` : `${Math.ceil(file.size / 1024)} KB`;
    const remove = element("button", "×", "file-remove");
    remove.type = "button";
    remove.setAttribute("aria-label", `Remove ${file.name}`);
    remove.disabled = processing;
    remove.addEventListener("click", () => {
      files.splice(index, 1);
      renderFiles();
      $("files").focus();
      errorMessage("import-error");
    });
    row.append(element("span", file.name.split(".").at(-1).toUpperCase(), "file-type"),
      element("span", file.name, "file-name"), element("span", size, "file-size"), remove);
    return row;
  }));
}

function addFiles(incoming) {
  if (processing) return;
  const errors = [];
  for (const file of incoming) {
    if (!/\.(docx|xlsx)$/i.test(file.name) || file.size === 0 || file.size > 30 * 1024 ** 2) {
      errors.push(`${file.name} · Choose a non-empty .docx or .xlsx file up to 30 MB.`);
    } else if (!files.some(item => item.name === file.name && item.size === file.size && item.lastModified === file.lastModified)) {
      files.push(file);
    }
  }
  renderFiles();
  errorMessage("import-error", errors.join("\n"));
}

$("files").addEventListener("change", event => {
  addFiles(event.target.files);
  event.target.value = "";
});

for (const type of ["dragenter", "dragover", "dragleave", "drop"]) {
  $("drop-zone").addEventListener(type, event => {
    event.preventDefault();
    $("drop-zone").classList.toggle("dragging", !processing && (type === "dragenter" || type === "dragover"));
    if (type === "drop") addFiles(event.dataTransfer.files);
  });
}

function updateModeHelp() {
  $("mode-help").textContent = modeHelp[$("mode").value];
}

$("mode").addEventListener("change", updateModeHelp);
updateModeHelp();

function settings() {
  return { provider: currentProvider, key: $("api-key").value.trim(), model: $("model").value.trim() };
}

function showKey(visible) {
  $("api-key").type = visible ? "text" : "password";
  $("show-key").textContent = visible ? "Hide" : "Show";
  $("show-key").setAttribute("aria-pressed", String(visible));
}

$("show-key").addEventListener("click", () => showKey($("api-key").type === "password"));

function setModels(models) {
  $("models").replaceChildren(...models.map(model => {
    const option = document.createElement("option");
    option.value = model.id;
    if (model.name !== model.id) option.label = model.name;
    return option;
  }));
}

$("provider").addEventListener("change", () => {
  settingsByProvider.set(currentProvider, settings());
  currentProvider = $("provider").value;
  const previous = settingsByProvider.get(currentProvider);
  $("api-key").value = previous?.key || "";
  $("model").value = previous?.model || "";
  $("api-key").placeholder = `Enter your ${providerNames[currentProvider]} API key`;
  $("model-status").textContent = "";
  setModels([]);
  showKey(false);
  errorMessage("import-error");
});

function lockImport() {
  for (const id of ["files", "mode", "provider", "api-key", "show-key", "model", "load-models", "process"]) {
    $(id).disabled = processing || loadingModels;
  }
  for (const button of $("file-list").querySelectorAll("button")) button.disabled = processing;
}

$("load-models").addEventListener("click", async () => {
  const config = settings();
  if (!config.key) {
    $("model-status").textContent = `Enter your ${providerNames[currentProvider]} API key to load models.`;
    $("api-key").focus();
    return;
  }
  loadingModels = true;
  lockImport();
  setModels([]);
  $("model-spinner").hidden = false;
  $("model-status").textContent = "Loading your available models…";
  let loaded = false;
  try {
    const response = await request("/api/models", { settings: config });
    const { models } = await response.json();
    setModels(models);
    loaded = models.length > 0;
    $("model-status").textContent = loaded
      ? `${countText(models.length, "model")} available. Open the Model field to choose one.`
      : "No models were listed for this key. You can enter a model ID directly.";
  } catch (error) {
    $("model-status").textContent = error.message;
  } finally {
    loadingModels = false;
    $("model-spinner").hidden = true;
    lockImport();
    if (loaded) $("model").focus();
  }
});

async function extractFile(file) {
  if (extractedByFile.has(file)) return extractedByFile.get(file);
  try {
    const response = await request(`/api/extract?name=${encodeURIComponent(file.name)}`, file, "application/octet-stream");
    const { entries } = await response.json();
    extractedByFile.set(file, entries);
    return entries;
  } catch (error) {
    throw new Error(`${file.name} · ${error.message}`);
  }
}

$("import-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (processing || loadingModels) return;
  errorMessage("import-error");
  $("import-status").textContent = "";
  const config = settings();
  if (!files.length || !config.key || !config.model) {
    const field = !files.length ? "files" : !config.key ? "api-key" : "model";
    errorMessage("import-error", {
      files: "Add at least one Word or Excel file.", "api-key": "Enter your API key.",
      model: "Load models to choose one, or enter a model ID.",
    }[field]);
    $(field).focus();
    return;
  }
  processing = true;
  lockImport();
  $("import-activity").hidden = false;
  const progress = $("import-progress");
  progress.max = files.length;
  progress.value = 0;
  progress.hidden = false;
  const entries = [];
  const noText = [];
  const usedSources = new Set();
  try {
    for (const [index, file] of files.entries()) {
      const action = extractedByFile.has(file) ? "Using imported file" : "Reading file";
      $("import-status").textContent = `${action} ${index + 1} of ${files.length} · ${file.name}`;
      const extracted = await extractFile(file);
      let source = file.name;
      for (let suffix = 2; usedSources.has(source); suffix++) source = `${file.name} (${suffix})`;
      usedSources.add(source);
      if (extracted.length === 0) noText.push(source);
      for (const item of extracted) entries.push({ ...item, file: source });
      progress.value = index + 1;
    }
    if (!entries.length) throw new Error("No comments or readable text were found in these files.");
    progress.hidden = true;
    $("import-status").textContent = `${countText(files.length, "file")} read. Waiting for ${providerNames[config.provider]} to group the comments…`;
    const response = await request("/api/group", { settings: config, entries, mode: $("mode").value });
    const data = await response.json();
    if (!data.comments.length) {
      throw new Error("No comments matched this import setting. Choose Include every text entry to review the available text.");
    }
    comments = data.comments;
    topics = new Map();
    comments.forEach((comment, index) => {
      if (!topics.has(comment.topic)) topics.set(comment.topic, []);
      topics.get(comment.topic).push(index);
    });
    reviewSettings = config;
    decisions.clear();
    drafts.clear();
    commentIndex = 0;
    const reviewedSources = new Set(comments.map(comment => comment.file));
    const noMatches = [...usedSources].filter(source => !reviewedSources.has(source) && !noText.includes(source));
    const importNotes = [];
    if (noText.length) importNotes.push(`No readable entries in ${noText.join(", ")}.`);
    if (noMatches.length) importNotes.push(`No comments matched the import setting in ${noMatches.join(", ")}.`);
    $("review-description").textContent = [
      `${countText(comments.length, "comment")} across ${countText(topics.size, "topic")} from ${countText(reviewedSources.size, "file")}.`,
      ...importNotes,
    ].join(" ");
    renderReview();
    showScreen("review");
  } catch (error) {
    errorMessage("import-error", error.message);
  } finally {
    processing = false;
    $("import-activity").hidden = true;
    progress.hidden = true;
    $("import-status").textContent = "";
    lockImport();
  }
});

function currentDraft() {
  return { decision: radioButtons.find(button => button.checked)?.value || "", response: $("response").value };
}

function updateResponseLabel(decision) {
  const [label, placeholder] = labels[decision] || labels.default;
  $("response-label").textContent = label;
  $("response").placeholder = placeholder;
}

$("decision-form").addEventListener("input", () => {
  const draft = currentDraft();
  drafts.set(comments[commentIndex].id, draft);
  updateResponseLabel(draft.decision);
  errorMessage("decision-error");
});

function renderReview(focus = false) {
  const comment = comments[commentIndex];
  const previous = drafts.get(comment.id) || decisions.get(comment.id);
  $("review-progress").max = comments.length;
  $("review-progress").value = decisions.size;
  $("progress-label").textContent = `${decisions.size} of ${comments.length} reviewed`;
  $("comment-topic").textContent = comment.topic;
  $("comment-position").textContent = `${commentIndex + 1} of ${comments.length}`;
  $("comment-source").textContent = [comment.file, comment.location, comment.author, comment.kind].filter(Boolean).join(" · ");
  $("comment-title").textContent = `Comment ${commentIndex + 1} of ${comments.length}, ${comment.topic}`;
  $("comment-text").textContent = comment.text;
  $("comment-context-block").hidden = !comment.context;
  $("comment-context-block").open = false;
  $("comment-context").textContent = comment.context;
  for (const radio of radioButtons) radio.checked = radio.value === previous?.decision;
  $("response").value = previous?.response || "";
  updateResponseLabel(previous?.decision);
  errorMessage("decision-error");
  $("previous").disabled = commentIndex === 0;
  $("topic-list").replaceChildren(...Array.from(topics, ([topic, indices]) => {
    const li = document.createElement("li");
    const button = element("button", topic, "topic-button");
    button.type = "button";
    const completed = indices.filter(index => decisions.has(comments[index].id)).length;
    button.append(element("small", `${completed}/${indices.length}`));
    button.setAttribute("aria-label", `${topic}, ${completed} of ${indices.length} reviewed`);
    if (topic === comment.topic) button.setAttribute("aria-current", "true");
    button.addEventListener("click", () => {
      commentIndex = indices.find(index => !decisions.has(comments[index].id)) ?? indices[0];
      renderReview(true);
    });
    li.append(button);
    return li;
  }));
  if (focus) $("comment-title").focus();
}

$("previous").addEventListener("click", () => {
  if (commentIndex > 0) {
    commentIndex--;
    renderReview(true);
  }
});

$("decision-form").addEventListener("submit", event => {
  event.preventDefault();
  const comment = comments[commentIndex];
  const draft = currentDraft();
  draft.response = draft.response.trim();
  if (!draft.decision) {
    errorMessage("decision-error", "Choose Respond, Skip, or Insert to continue.");
    radioButtons[0].focus();
    return;
  }
  if (draft.decision !== "skip" && !draft.response) {
    errorMessage("decision-error", draft.decision === "insert" ? "Enter your proposed edit." : "Enter your response.");
    $("response").focus();
    return;
  }
  decisions.set(comment.id, draft);
  drafts.delete(comment.id);
  if (decisions.size === comments.length) {
    openReport();
  } else {
    const next = comments.findIndex((entry, index) => index > commentIndex && !decisions.has(entry.id));
    commentIndex = next < 0 ? comments.findIndex(entry => !decisions.has(entry.id)) : next;
    renderReview(true);
  }
});

function openReport() {
  const totals = { respond: 0, skip: 0, insert: 0 };
  for (const { decision } of decisions.values()) totals[decision]++;
  $("decision-totals").replaceChildren(...[["Responses", totals.respond], ["Skipped", totals.skip], ["Proposed edits", totals.insert]].map(([name, total]) => {
    const item = document.createElement("div");
    item.append(element("dt", name), element("dd", total));
    return item;
  }));
  $("report-question").textContent = "Do you want a report?";
  $("report-status").textContent = "";
  $("finish").hidden = false;
  errorMessage("report-error");
  showScreen("report");
}

$("finish").addEventListener("click", () => {
  $("report-question").textContent = "You can download a Word report anytime before starting a new review.";
  $("finish").hidden = true;
  $("restart").focus();
});

$("revisit").addEventListener("click", () => {
  renderReview();
  showScreen("review");
});

$("restart").addEventListener("click", () => {
  files = [];
  comments = [];
  topics.clear();
  decisions.clear();
  drafts.clear();
  reviewSettings = null;
  errorMessage("import-error");
  renderFiles();
  showScreen("import");
});

$("download").addEventListener("click", async () => {
  const buttons = [$("download"), $("finish"), $("revisit"), $("restart")];
  for (const button of buttons) button.disabled = true;
  $("report-spinner").hidden = false;
  $("report-status").textContent = "Writing the topic summaries and assembling your Word report…";
  errorMessage("report-error");
  try {
    const entries = comments.map(comment => ({ ...comment, ...decisions.get(comment.id) }));
    const response = await request("/api/report", { settings: reviewSettings, entries });
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = "comment-review-report.docx";
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    $("report-status").textContent = "Your Word report is ready. Check your browser’s downloads.";
  } catch (error) {
    $("report-status").textContent = "";
    errorMessage("report-error", error.message);
  } finally {
    $("report-spinner").hidden = true;
    for (const button of buttons) button.disabled = false;
  }
});
