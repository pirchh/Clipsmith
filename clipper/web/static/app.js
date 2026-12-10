"use strict";

/* ------------------------------------------------------------------ tiny helpers */

const $ = (sel, el = document) => el.querySelector(sel);

// h("div", {class: "x", onclick: fn}, child, "text", ...) -> element. Text is always a text node (no HTML injection).
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === false || v == null) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k in el && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

async function call(method, url, body) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `${res.status} ${res.statusText}`);
  return data;
}
const api = {
  get: (u) => call("GET", u),
  post: (u, b) => call("POST", u, b ?? {}),
  put: (u, b) => call("PUT", u, b),
  patch: (u, b) => call("PATCH", u, b),
  del: (u) => call("DELETE", u),
};

function toast(msg, err = false) {
  const t = h("div", { class: "toast" + (err ? " err" : "") }, msg);
  $("#toasts").append(t);
  setTimeout(() => t.remove(), err ? 7000 : 3500);
}

const fmtBytes = (n) => {
  if (!n) return "0 MB";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(n >= 100 || i < 2 ? 0 : 1)} ${u[i]}`;
};
const fmtTime = (s) => {
  if (s == null) return "";
  s = Math.max(0, s);
  const hh = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60), ss = Math.floor(s % 60);
  return hh ? `${hh}:${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}` : `${mm}:${String(ss).padStart(2, "0")}`;
};
const isMac = /Mac/i.test(navigator.platform || navigator.userAgent);
const STAGES = { download: "Downloading", transcribe: "Transcribing", pick: "Finding the best moments", render: "Rendering clips" };

let STATUS = {};
let SETTINGS = {};
let TIKTOK = {};
let pollTimer = null;
function poll(fn, ms) {
  clearInterval(pollTimer);
  pollTimer = setInterval(() => fn().catch(() => {}), ms);
}

/* ------------------------------------------------------------------ status pill */

async function refreshStatus() {
  try {
    STATUS = await api.get("/api/status");
  } catch {
    STATUS = {};
    const pill = $("#status-pill");
    pill.replaceChildren(h("span", { class: "dot off" }), h("span", {}, "Server stopped"));
    return;
  }
  const pill = $("#status-pill");
  const text = STATUS.busy ? `Working · ${STATUS.queued} in queue` : "Idle";
  pill.replaceChildren(h("span", { class: "dot " + (STATUS.busy ? "busy" : "on") }), h("span", {}, text));
}

/* ------------------------------------------------------------------ keyed grid updates */

// Replace only cards whose data changed, so polling doesn't interrupt a playing preview.
function syncGrid(grid, items, keyOf, sigOf, build) {
  const existing = new Map([...grid.children].map((el) => [el.dataset.key, el]));
  const wanted = new Set();
  let prev = null;
  for (const item of items) {
    const key = String(keyOf(item));
    wanted.add(key);
    const sig = sigOf(item);
    let el = existing.get(key);
    if (!el || el.dataset.sig !== sig) {
      const fresh = build(item);
      fresh.dataset.key = key;
      fresh.dataset.sig = sig;
      if (el) el.replaceWith(fresh);
      el = fresh;
    }
    const after = prev ? prev.nextSibling : grid.firstChild;
    if (el !== after) grid.insertBefore(el, after);
    prev = el;
  }
  for (const [key, el] of existing) if (!wanted.has(key)) el.remove();
}

/* ------------------------------------------------------------------ picker notice */

function claudeSignInButton() {
  const b = h("button", { class: "btn primary", style: { padding: "7px 14px", fontSize: "14px" } }, "Sign in to Claude");
  b.onclick = async (e) => {
    e.stopPropagation();
    b.disabled = true;
    try {
      await api.post("/api/claude/login");
      toast("A sign-in window opened. Finish signing in there (it opens your browser); this page updates by itself.");
      const timer = setInterval(async () => {
        await refreshStatus();
        if (STATUS.claude_signed_in) { clearInterval(timer); toast("Claude Code is signed in."); route(); }
      }, 3000);
      setTimeout(() => { clearInterval(timer); b.disabled = false; }, 5 * 60 * 1000);
    } catch (err) { toast(err.message, true); b.disabled = false; }
  };
  return b;
}

function pickerNotice() {
  const picker = SETTINGS.picker || "claude";
  if (picker === "claude" && STATUS.claude === false) {
    const cmd = isMac ? "curl -fsSL https://claude.ai/install.sh | bash" : "irm https://claude.ai/install.ps1 | iex";
    return h("div", { class: "notice" },
      "Claude Code isn't installed, so clips can't be picked yet. Install it with ",
      h("code", {}, cmd), ", run ", h("code", {}, "claude"), " once in a new terminal to sign in. This page updates by itself. ",
      "Or switch to a local model in ", h("a", { href: "#/settings", style: { textDecoration: "underline" } }, "Settings"), ".");
  }
  if (picker === "claude" && STATUS.claude && STATUS.claude_signed_in === false) {
    return h("div", { class: "notice" },
      h("div", { style: { display: "flex", gap: "12px", alignItems: "center", flexWrap: "wrap" } },
        h("span", { style: { flex: "1 1 280px" } }, "Claude Code is installed but not signed in, so clips can't be picked yet."),
        claudeSignInButton()));
  }
  if (picker === "ollama" && !STATUS.ollama_models) {
    return h("div", { class: "notice" },
      "Ollama isn't running. Start it (or install it from ollama.com), then run ",
      h("code", {}, `ollama pull ${SETTINGS.ollama_model || "qwen3:14b"}`), ".");
  }
  return null;
}

/* ------------------------------------------------------------------ projects view */

function optionsForm(defaults) {
  const f = {
    clips: h("input", { type: "number", min: 1, max: 30, value: defaults.clips }),
    min_len: h("input", { type: "number", min: 5, max: 170, value: defaults.min_len }),
    max_len: h("input", { type: "number", min: 10, max: 180, value: defaults.max_len }),
    layout: h("select", {},
      ...[["auto", "Auto"], ["track", "Follow face"], ["split", "Stream (facecam + game)"], ["fit", "Full frame"]]
        .map(([v, t]) => h("option", { value: v, selected: v === defaults.layout }, t))),
    from: h("input", { type: "text", placeholder: "e.g. 1:00:00" }),
    to: h("input", { type: "text", placeholder: "e.g. 2:30:00" }),
    banner: h("input", { type: "checkbox", checked: !!defaults.banner }),
    context: h("input", { type: "text", value: defaults.context || "", placeholder: "Who's the creator / audience? What should clips focus on?" }),
  };
  const el = h("div", { class: "options hidden" },
    h("label", { class: "field" }, "Number of clips", f.clips),
    h("label", { class: "field" }, "Min length (s)", f.min_len),
    h("label", { class: "field" }, "Max length (s)", f.max_len),
    h("label", { class: "field" }, "Framing", f.layout),
    h("label", { class: "field" }, "Only from", f.from),
    h("label", { class: "field" }, "Only to", f.to),
    h("label", { class: "field wide" }, "Context for the picker (optional)", f.context),
    h("label", { class: "check wide" }, f.banner, "Pin the headline as a banner on the video"),
  );
  const read = () => ({
    clips: +f.clips.value || defaults.clips, min_len: +f.min_len.value || defaults.min_len,
    max_len: +f.max_len.value || defaults.max_len, layout: f.layout.value, banner: f.banner.checked,
    from: f.from.value.trim(), to: f.to.value.trim(), context: f.context.value.trim(),
  });
  return { el, read };
}

function uploadFile(file, options, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const fd = new FormData();
    fd.append("file", file);
    fd.append("options", JSON.stringify(options));
    xhr.open("POST", "/api/upload");
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText); } catch {}
      xhr.status < 300 ? resolve(data) : reject(new Error(data.detail || xhr.statusText));
    };
    xhr.onerror = () => reject(new Error("upload failed"));
    xhr.send(fd);
  });
}

function projectCard(v) {
  const open = () => (location.hash = `#/video/${v.id}`);
  const active = v.status === "processing" || v.status === "queued";
  const chipText = { queued: "In queue", processing: STAGES[v.stage] || "Working", ready: `${v.clip_count} clips`, error: "Needs attention" }[v.status];
  const indeterminate = v.status === "queued" || v.stage === "pick";
  const del = async (e) => {
    e.stopPropagation();
    await confirmDeleteVideo(v);
  };
  return h("div", { class: "pcard" },
    h("div", { class: "thumb", onclick: open, style: v.thumb_url ? { backgroundImage: `url("${v.thumb_url}")` } : {} },
      v.thumb_url ? null : h("div", { class: "ph" }, "🎬"),
      h("span", { class: `status-chip ${v.status}` }, chipText)),
    h("div", { class: "body" },
      h("div", { class: "title", onclick: open, title: v.title || v.source }, v.title || v.source),
      active ? [
        h("div", { class: "stage" }, h("span", {}, v.status === "queued" ? "Waiting in queue" : STAGES[v.stage] || "Starting"),
          h("span", {}, indeterminate ? "" : `${Math.round((v.progress || 0) * 100)}%`)),
        h("div", { class: "progress" + (indeterminate ? " indeterminate" : "") }, h("div", { style: { width: `${(v.progress || 0) * 100}%` } })),
      ] : null,
      v.status === "error" ? h("div", { class: "notice error", style: { margin: 0 } }, v.error || "Something went wrong") : null,
      h("div", { class: "meta" },
        v.duration ? h("span", {}, fmtTime(v.duration)) : null,
        v.clip_count ? h("span", {}, `${v.saved_count} saved`) : null,
        v.posted_count ? h("span", {}, `${v.posted_count} posted`) : null,
        h("span", {}, v.kind === "upload" ? "Uploaded file" : new URL(v.source).hostname.replace("www.", ""))),
      h("div", { class: "actions" },
        h("button", { class: "btn", onclick: open }, v.clip_count ? "Review clips" : "Open"),
        v.status === "error" ? h("button", { class: "btn", onclick: async (e) => {
          e.stopPropagation();
          try { await api.post(`/api/videos/${v.id}/retry`); toast("Queued again"); } catch (err) { toast(err.message, true); }
        } }, "Retry") : null,
        h("div", { style: { flex: 1 } }),
        h("button", { class: "btn icon danger", title: "Delete project and its files", onclick: del, disabled: v.status === "processing" }, "🗑"))));
}

async function viewProjects() {
  SETTINGS = await api.get("/api/settings");
  const opts = optionsForm(SETTINGS);
  const links = h("textarea", { placeholder: "Paste YouTube or Twitch links, one per line" });
  const fileInput = h("input", { type: "file", accept: "video/*", multiple: true, class: "hidden" });
  const dropLabel = h("span", {}, "or drop / choose video files");
  const drop = h("label", { class: "dropzone" }, "📁 ", dropLabel, fileInput);
  const noticeSlot = h("div");
  const optToggle = h("button", { class: "btn ghost", onclick: () => opts.el.classList.toggle("hidden") }, "⚙ Options");

  const go = h("button", { class: "btn primary" }, "Get clips");
  go.onclick = async () => {
    const urls = links.value.split(/\s+/).map((s) => s.trim()).filter(Boolean);
    if (!urls.length) return toast("Paste at least one link", true);
    go.disabled = true;
    try {
      const r = await api.post("/api/videos", { urls, options: opts.read() });
      links.value = "";
      toast(`Added ${r.ids.length} video${r.ids.length > 1 ? "s" : ""} to the queue`);
      await refreshProjects(grid);
    } catch (e) { toast(e.message, true); }
    go.disabled = false;
  };

  const handleFiles = async (files) => {
    for (const file of files) {
      try {
        await uploadFile(file, opts.read(), (p) => (dropLabel.textContent = `Uploading ${file.name}… ${Math.round(p * 100)}%`));
        toast(`Added ${file.name}`);
      } catch (e) { toast(`${file.name}: ${e.message}`, true); }
    }
    dropLabel.textContent = "or drop / choose video files";
    fileInput.value = "";
    refreshProjects(grid);
  };
  fileInput.onchange = () => handleFiles([...fileInput.files]);
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("drag"); };
  drop.ondragleave = () => drop.classList.remove("drag");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("drag"); handleFiles([...e.dataTransfer.files]); };

  const grid = h("div", { class: "grid-projects" });
  const emptyState = h("div", { class: "empty hidden" }, h("div", { class: "big" }, "✂"),
    "No projects yet. Paste a link above to get your first clips.");

  $("#view").replaceChildren(
    h("section", { class: "hero" },
      h("h1", {}, "Turn long videos into viral clips"),
      h("p", { class: "sub" }, "Streams, podcasts, VODs. Runs on your computer. No watermark."),
      noticeSlot,
      h("div", { class: "linkbox" }, links,
        h("div", { class: "row" }, drop, optToggle, go), opts.el)),
    h("div", { class: "section-head" }, h("h2", {}, "Projects")),
    grid, emptyState);

  const update = async () => {
    await refreshProjects(grid, emptyState);
    noticeSlot.replaceChildren(pickerNotice() || "");
  };
  await refreshStatus();
  await update();
  poll(update, 2000);
}

async function refreshProjects(grid, emptyState) {
  const videos = await api.get("/api/videos");
  syncGrid(grid, videos, (v) => v.id,
    (v) => JSON.stringify([v.status, v.stage, Math.round((v.progress || 0) * 100), v.title, v.thumb_url, v.clip_count, v.saved_count, v.posted_count, v.error]),
    projectCard);
  if (emptyState) emptyState.classList.toggle("hidden", videos.length > 0);
}

/* ------------------------------------------------------------------ clip card */

function scoreClass(s) { return s >= 85 ? "hi" : s >= 70 ? "mid" : "lo"; }

function clipCard(c, ctx, onChange) {
  const frame = h("div", { class: "frame" },
    h("span", { class: `badge ${scoreClass(c.score)}` }, c.score),
    h("span", { class: "dur" }, `${Math.round(c.duration)}s`),
    c.status === "saved" && ctx === "review" ? h("span", { class: "tag-saved" }, "★ Saved") : null,
    c.posted ? h("span", { class: "tag-posted" }, "Posted") : null);
  const card = h("div", { class: "ccard" }, frame);

  if (c.render === "ready" && c.video_url) {
    frame.append(c.cover_url ? h("img", { src: c.cover_url, alt: "", loading: "lazy", draggable: "false" }) : h("div", { class: "overlay" }, "No cover"),
      h("div", { class: "play" }, h("span", {}, "▶")));
    // Drag the clip out of the page as a real .mp4 (Chrome/Edge): onto the desktop, a folder, or TikTok Studio's upload box.
    frame.draggable = true;
    frame.title = "Drag into TikTok Studio, or onto your desktop";
    frame.addEventListener("dragstart", (e) => {
      const name = (c.title || "clip").replace(/[^\w\- ]+/g, "").trim() || "clip";
      e.dataTransfer.effectAllowed = "copy";
      e.dataTransfer.setData("DownloadURL", `video/mp4:${name}.mp4:${location.origin}/api/clips/${c.id}/download`);
      e.dataTransfer.setData("text/uri-list", `${location.origin}/api/clips/${c.id}/download`);
    });
    frame.onclick = () => {
      if (frame.classList.contains("playing")) return;
      const vid = h("video", { src: c.video_url, controls: true, autoplay: true, playsInline: true });
      frame.querySelector("img")?.remove();
      frame.prepend(vid);
      frame.classList.add("playing");
    };
  } else {
    const msg = { pending: "Waiting to render…", rendering: "Rendering…", error: `Render failed${c.error ? ": " + c.error.slice(-140) : ""}` }[c.render] || "";
    frame.append(h("div", { class: "overlay" }, msg));
  }

  const save = h("button", { class: "btn" + (c.status === "saved" ? " on" : ""), title: c.status === "saved" ? "Unsave" : "Save to library",
    onclick: async () => {
      try { await api.patch(`/api/clips/${c.id}`, { status: c.status === "saved" ? "new" : "saved" }); onChange(); }
      catch (e) { toast(e.message, true); }
    } }, c.status === "saved" ? "★ Saved" : "☆ Save");
  const posted = h("button", { class: "btn" + (c.posted ? " posted" : ""), onclick: async () => {
      try { await api.patch(`/api/clips/${c.id}`, { posted: !c.posted }); onChange(); } catch (e) { toast(e.message, true); }
    } }, c.posted ? "✓ Posted" : "Mark posted");
  const ready = c.render === "ready";

  card.append(
    h("div", { class: "ctitle" }, c.title),
    ...(ctx === "library" ? [
      h("div", { class: "from" }, `from ${c.video_title || "video"}`),
      c.caption ? h("div", { class: "caption", title: c.caption }, c.caption) : "",
    ] : [h("div", { class: "from" }, `Starts at ${fmtTime(c.start)} in the video`), h("div", { class: "hook" }, c.reason || c.hook)]),
    h("div", { class: "actions" },
      ctx === "review" && !c.posted ? save : posted,
      h("button", { class: "btn icon", title: "Edit", onclick: () => openEdit(c, onChange) }, "✎"),
      h("a", { class: "btn icon", title: "Download video", href: ready ? `/api/clips/${c.id}/download` : null, "aria-disabled": !ready }, "⬇"),
      c.cover_url ? h("a", { class: "btn icon", title: "Download cover image", href: `/api/clips/${c.id}/download?what=cover` }, "🖼") : null,
      h("button", { class: "btn icon", title: "Show the video file in its folder (drag it from there into TikTok Studio)", disabled: !ready,
        onclick: async () => { try { await api.post(`/api/clips/${c.id}/reveal`); } catch (e) { toast(e.message, true); } } }, "📂"),
      h("div", { style: { flex: 1 } }),
      h("button", { class: "btn icon danger", title: "Delete clip", onclick: () => confirmDeleteClip(c, onChange) }, "🗑")),
    ctx === "library" ? tiktokRow(c, onChange) : "");
  return card;
}

const TT_LABEL = {
  queued: "Waiting to upload…", uploading: "Uploading to TikTok…", processing: "TikTok is processing…",
  inbox: "In your TikTok inbox", posted: "Posted on TikTok", error: "TikTok upload failed",
};

function tiktokRow(c, onChange) {
  const row = h("div", { class: "tt-row" });
  const st = c.tiktok_status;
  const copy = h("button", { class: "btn icon", title: c.caption ? "Copy the caption" : "Copy the title to use as a caption", onclick: async () => {
    try {
      await navigator.clipboard.writeText(c.caption || c.title);
      toast(`${c.caption ? "Caption" : "Title"} copied. Paste it into TikTok when you post.`);
    }
    catch { toast("Couldn't copy to the clipboard", true); }
  } }, "📋");
  const send = async () => {
    try {
      await api.post(`/api/clips/${c.id}/tiktok`);
      toast("Sending to TikTok…");
      onChange();
    } catch (e) { toast(e.message, true); }
  };
  const check = async () => {
    try { await api.post(`/api/clips/${c.id}/tiktok/check`); onChange(); } catch (e) { toast(e.message, true); }
  };
  if (!st) {
    row.append(h("button", { class: "btn tt", disabled: !TIKTOK.connected || c.render !== "ready",
      title: TIKTOK.connected ? "Upload to your TikTok inbox as a draft" : "Connect TikTok in Settings first", onclick: send },
      "Send to TikTok"), copy);
  } else {
    const busy = ["queued", "uploading", "processing"].includes(st);
    row.append(h("span", { class: `tt-status ${st}`, title: c.tiktok_error || "" }, busy ? h("span", { class: "dot busy" }) : null, TT_LABEL[st] || st));
    if (st === "processing" || st === "inbox") row.append(h("button", { class: "btn icon", title: "Check status on TikTok", onclick: check }, "↻"));
    if (st === "error" || st === "inbox") row.append(h("button", { class: "btn icon", title: "Send again", onclick: send, disabled: !TIKTOK.connected }, "⤴"));
    row.append(copy);
    if (st === "inbox") row.append(h("div", { class: "tt-hint" }, "Open TikTok and tap the inbox notification to finish and post it."));
    if (st === "error" && c.tiktok_error) row.append(h("div", { class: "tt-hint err" }, c.tiktok_error));
  }
  return row;
}

const clipSig = (c) => JSON.stringify([c.render, c.video_url, c.cover_url, c.title, c.caption, c.status, c.posted, c.score, c.start, c.duration, c.error,
  c.tiktok_status, c.tiktok_error, TIKTOK.connected]);

/* ------------------------------------------------------------------ video (review) view */

async function viewVideo(id) {
  let tab = "all";
  const head = h("div");
  const tabs = h("div", { class: "tabs" });
  const grid = h("div", { class: "grid-clips" });
  const empty = h("div", { class: "empty hidden" });
  $("#view").replaceChildren(h("a", { class: "back", href: "#/" }, "← All projects"), head,
    h("div", { class: "section-head" }, h("h2", {}, "Clips"), tabs), grid, empty);

  let lastHead = "";
  const update = async () => {
    let v;
    try { v = await api.get(`/api/videos/${id}`); }
    catch { location.hash = "#/"; return; }
    const headSig = JSON.stringify([v.status, v.stage, Math.round((v.progress || 0) * 100), v.title, v.thumb_url, v.error, v.clip_count]);
    if (headSig !== lastHead) { lastHead = headSig; head.replaceChildren(videoHeader(v)); }

    // Posted clips are done: they leave the review tabs and live under "Posted" (and in the Library).
    const open = v.clips.filter((c) => !c.posted);
    const inTab = {
      all: open,
      new: open.filter((c) => c.status === "new"),
      saved: open.filter((c) => c.status === "saved"),
      posted: v.clips.filter((c) => c.posted),
    };
    tabs.replaceChildren(...[["all", "All"], ["new", "To review"], ["saved", "Saved"], ["posted", "Posted"]].map(([k, label]) =>
      h("button", { class: tab === k ? "active" : "", onclick: () => { tab = k; update(); } }, label, h("span", { class: "count" }, inTab[k].length))));
    const shown = inTab[tab];
    syncGrid(grid, shown, (c) => c.id, clipSig, (c) => clipCard(c, "review", update));
    empty.classList.toggle("hidden", shown.length > 0);
    empty.replaceChildren(v.status === "ready" || v.status === "error"
      ? (v.clips.length ? "Nothing in this tab." : "No clips for this video.")
      : "Clips will show up here as they're made.");
  };
  await update();
  poll(update, 2000);
}

function videoHeader(v) {
  const active = v.status === "processing" || v.status === "queued";
  const indeterminate = v.status === "queued" || v.stage === "pick";
  return h("div", { class: "vhead" },
    h("div", { class: "thumb", style: v.thumb_url ? { backgroundImage: `url("${v.thumb_url}")` } : {} }),
    h("div", { class: "info" },
      h("h1", {}, v.title || v.source),
      h("div", { class: "meta" },
        v.duration ? h("span", {}, `⏱ ${fmtTime(v.duration)}`) : null,
        h("span", {}, `${v.clip_count} clips · ${v.saved_count} saved · ${v.posted_count} posted`),
        v.kind === "url" ? h("a", { href: v.source, target: "_blank", rel: "noopener noreferrer", style: { textDecoration: "underline" } }, "Source") : h("span", {}, v.source)),
      active ? [
        h("div", { class: "stage" }, h("span", {}, v.status === "queued" ? "Waiting in queue" : STAGES[v.stage] || "Working"),
          h("span", {}, indeterminate ? "" : `${Math.round((v.progress || 0) * 100)}%`)),
        h("div", { class: "progress" + (indeterminate ? " indeterminate" : ""), style: { maxWidth: "520px" } },
          h("div", { style: { width: `${(v.progress || 0) * 100}%` } })),
      ] : null,
      v.error ? h("div", { class: "notice error", style: { margin: 0, maxWidth: "720px" } }, v.error) : null,
      h("div", { style: { display: "flex", gap: "8px", marginTop: "4px" } },
        v.status === "error" ? h("button", { class: "btn", onclick: async () => {
          try { await api.post(`/api/videos/${v.id}/retry`); toast("Queued again"); } catch (e) { toast(e.message, true); }
        } }, "Retry") : null,
        h("button", { class: "btn danger", disabled: v.status === "processing", onclick: () => confirmDeleteVideo(v, () => (location.hash = "#/")) }, "Delete project"))));
}

/* ------------------------------------------------------------------ library view */

async function viewLibrary() {
  let tab = "0";
  const tabs = h("div", { class: "tabs" });
  const grid = h("div", { class: "grid-clips" });
  const empty = h("div", { class: "empty hidden" });
  $("#view").replaceChildren(
    h("h1", {}, "Library"),
    h("p", { class: "sub", style: { marginBottom: "22px" } }, "Clips you saved. Post them, then delete them to free up space. When the last clip from a video is gone, its source video is removed too."),
    h("div", { class: "section-head" }, h("h2", {}, "Saved clips"), tabs), grid, empty);

  const update = async () => {
    TIKTOK = await api.get("/api/tiktok");
    const all = await api.get("/api/clips?status=saved");
    const counts = { "0": all.filter((c) => !c.posted).length, "1": all.filter((c) => c.posted).length, all: all.length };
    tabs.replaceChildren(...[["0", "Not posted"], ["1", "Posted"], ["all", "All"]].map(([k, label]) =>
      h("button", { class: tab === k ? "active" : "", onclick: () => { tab = k; update(); } }, label, h("span", { class: "count" }, counts[k]))));
    const shown = all.filter((c) => tab === "all" || String(+c.posted) === tab);
    syncGrid(grid, shown, (c) => c.id, clipSig, (c) => clipCard(c, "library", update));
    empty.classList.toggle("hidden", shown.length > 0);
    empty.replaceChildren(all.length ? "Nothing in this tab." : "No saved clips yet. Save clips from a project to collect them here.");
  };
  await update();
  poll(update, 4000);
}

/* ------------------------------------------------------------------ settings view */

async function viewSettings() {
  SETTINGS = await api.get("/api/settings");
  await refreshStatus();
  let picker = SETTINGS.picker;
  const claudeModel = h("select", {}, ...["opus", "sonnet"].map((m) => h("option", { value: m, selected: SETTINGS.claude_model === m }, m)));
  const ollamaModel = h("input", { type: "text", value: SETTINGS.ollama_model });
  const ollamaHost = h("input", { type: "text", value: SETTINGS.ollama_host });
  const opts = optionsForm(SETTINGS);
  opts.el.classList.remove("hidden");
  [...opts.el.querySelectorAll("label")].filter((l) => /Only (from|to)/.test(l.textContent)).forEach((l) => l.remove());

  const option = (key, title, desc, ok, okText, badText, extra = null) => h("div", {
    class: "picker-opt" + (picker === key ? " sel" : ""),
    onclick: (e) => { picker = key; e.currentTarget.parentElement.querySelectorAll(".picker-opt").forEach((x) => x.classList.toggle("sel", x === e.currentTarget)); },
  },
    h("input", { type: "radio", name: "picker", checked: picker === key }),
    h("div", {}, h("div", { class: "t" }, title, h("span", { class: "pill" }, h("span", { class: "dot " + (ok ? "on" : "off") }), ok ? okText : badText)),
      h("div", { class: "d" }, desc), extra ? h("div", { style: { marginTop: "10px" } }, extra) : null));

  const save = h("button", { class: "btn primary" }, "Save settings");
  save.onclick = async () => {
    const o = opts.read();
    try {
      SETTINGS = await api.put("/api/settings", {
        picker, claude_model: claudeModel.value, ollama_model: ollamaModel.value.trim(), ollama_host: ollamaHost.value.trim(),
        clips: o.clips, min_len: o.min_len, max_len: o.max_len, layout: o.layout, banner: o.banner, context: o.context,
      });
      toast("Settings saved");
    } catch (e) { toast(e.message, true); }
  };

  $("#view").replaceChildren(
    h("h1", { style: { marginBottom: "22px" } }, "Settings"),
    h("div", { class: "panel" }, h("h2", {}, "Who picks the clips"),
      h("div", {},
        option("claude", "Claude Code", "Best picks. Uses your Claude subscription through the Claude Code app; no API key.",
          STATUS.claude && STATUS.claude_signed_in !== false,
          "Ready", STATUS.claude ? "Not signed in" : "Not installed",
          STATUS.claude && STATUS.claude_signed_in === false ? claudeSignInButton() : null),
        option("ollama", "Ollama (local model)", "Free and offline. Runs on your GPU. Picks are noticeably weaker.",
          !!STATUS.ollama_models, "Running", "Not running")),
      h("div", { class: "settings-grid", style: { marginTop: "8px" } },
        h("label", { class: "field" }, "Claude model", claudeModel),
        h("label", { class: "field" }, "Ollama model", ollamaModel),
        h("label", { class: "field" }, "Ollama address", ollamaHost))),
    h("div", { class: "panel" }, h("h2", {}, "Defaults for new videos"), opts.el),
    tiktokPanel(),
    h("div", { class: "panel" }, h("h2", {}, "Storage"),
      h("p", { class: "sub" }, "Everything lives in ", h("span", { class: "code" }, STATUS.data_dir || "data"),
        ` (${fmtBytes(STATUS.data_bytes)} used). Deleting the last clip of a video also deletes its source video.`)),
    h("div", { style: { display: "flex", justifyContent: "flex-end" } }, save));
}

/* ------------------------------------------------------------------ TikTok settings panel */

function tiktokPanel() {
  const panel = h("div", { class: "panel" });
  const render = async () => {
    TIKTOK = await api.get("/api/tiktok");
    if (TIKTOK.notice) toast(TIKTOK.notice.message, !TIKTOK.notice.ok);
    const key = h("input", { type: "text", placeholder: TIKTOK.configured ? `Saved (${TIKTOK.client_key_hint})` : "Client key" });
    const secret = h("input", { type: "password", placeholder: TIKTOK.configured ? "Saved (leave empty to keep)" : "Client secret", autocomplete: "off" });
    const saveKeys = h("button", { class: "btn" }, "Save keys");
    saveKeys.onclick = async () => {
      if (!key.value.trim() && TIKTOK.configured) return toast("Enter the client key to change it", true);
      try {
        await api.put("/api/tiktok/config", { client_key: key.value.trim(), client_secret: secret.value.trim() });
        toast("TikTok keys saved");
        render();
      } catch (e) { toast(e.message, true); }
    };
    const redirect = h("span", { class: "code" }, TIKTOK.redirect_uri);
    const copyRedirect = h("button", { class: "btn icon", title: "Copy", onclick: () => navigator.clipboard.writeText(TIKTOK.redirect_uri).then(() => toast("Copied")) }, "📋");

    let account;
    if (TIKTOK.connected) {
      account = h("div", { class: "tt-account" },
        h("span", { class: "pill" }, h("span", { class: "dot on" }), `Connected${TIKTOK.display_name ? " as " + TIKTOK.display_name : ""}`),
        h("span", { class: "sub" }, `${TIKTOK.sends_24h} of ${TIKTOK.pending_limit} drafts sent in the last 24 hours`),
        h("div", { style: { flex: 1 } }),
        h("button", { class: "btn danger", onclick: async () => { await api.post("/api/tiktok/disconnect"); toast("TikTok disconnected"); render(); } }, "Disconnect"));
    } else {
      account = h("div", { class: "tt-account" },
        h("span", { class: "pill" }, h("span", { class: "dot off" }), "Not connected"),
        h("div", { style: { flex: 1 } }),
        TIKTOK.configured ? h("a", { class: "btn primary", href: "/tiktok/connect" }, "Connect TikTok")
                          : h("button", { class: "btn primary", disabled: true, title: "Save your app keys first" }, "Connect TikTok"));
    }

    panel.replaceChildren(
      h("h2", {}, "TikTok"),
      h("p", { class: "sub", style: { marginBottom: "14px" } },
        "Send saved clips to your TikTok inbox as drafts. You add the caption and sounds and post from the TikTok app. ",
        "TikTok allows 5 drafts per 24 hours.", TIKTOK.test_mode ? " (Test mode: talking to a fake TikTok server.)" : ""),
      account,
      h("details", { class: "tt-setup", open: !TIKTOK.configured },
        h("summary", {}, TIKTOK.configured ? "App keys and setup" : "One-time setup (about 10 minutes)"),
        h("ol", {},
          h("li", {}, "Sign in at ", h("a", { href: "https://developers.tiktok.com/", target: "_blank", rel: "noopener noreferrer" }, "developers.tiktok.com"), " and create an app."),
          h("li", {}, "Choose the ", h("b", {}, "Desktop"), " platform, and add the ", h("b", {}, "Login Kit"), " and ", h("b", {}, "Content Posting API"), " products (scopes ", h("span", { class: "code" }, "user.info.basic"), " and ", h("span", { class: "code" }, "video.upload"), ")."),
          h("li", {}, "Add this redirect URI to Login Kit: ", redirect, " ", copyRedirect),
          h("li", {}, "Use a Sandbox and add your TikTok account as a target user, or submit the app for review."),
          h("li", {}, "Paste the app's client key and client secret here, save, then click Connect TikTok.")),
        h("div", { class: "settings-grid", style: { marginTop: "12px" } },
          h("label", { class: "field" }, "Client key", key),
          h("label", { class: "field" }, "Client secret", secret),
          h("div", { style: { display: "flex", alignItems: "flex-end" } }, saveKeys))));
  };
  render().catch((e) => panel.replaceChildren(h("div", { class: "notice error" }, `TikTok settings: ${e.message}`)));
  return panel;
}

/* ------------------------------------------------------------------ modals */

function modal(content, wide = false) {
  const bg = h("div", { class: "modal-bg" });
  const box = h("div", { class: "modal" + (wide ? " wide" : "") }, content);
  bg.append(box);
  const close = () => { bg.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => e.key === "Escape" && close();
  bg.addEventListener("mousedown", (e) => e.target === bg && close());
  document.addEventListener("keydown", onKey);
  document.body.append(bg);
  return close;
}

async function confirmDeleteClip(c, after) {
  let p;
  try { p = await api.get(`/api/clips/${c.id}/delete-preview`); } catch (e) { return toast(e.message, true); }
  const total = p.clip_bytes + p.source_bytes + p.work_bytes;
  const del = h("button", { class: "btn danger", style: { borderColor: "rgba(239,68,68,.5)", color: "#fca5a5" } }, `Delete · free ${fmtBytes(total)}`);
  const close = modal([
    h("h2", {}, "Delete this clip?"),
    h("div", { class: "free" }, "This permanently removes:",
      h("ul", {},
        h("li", {}, `The clip and its cover (${fmtBytes(p.clip_bytes)})`),
        p.removes_source ? h("li", {}, `The source video "${p.video_title}" (${fmtBytes(p.source_bytes)}), because this is its last clip`) : null,
        p.removes_source && p.work_bytes ? h("li", {}, `Its transcript and work files (${fmtBytes(p.work_bytes)})`) : null),
      h("p", {}, "This can't be undone.")),
    h("div", { class: "foot" }, h("button", { class: "btn", onclick: () => close() }, "Cancel"), del),
  ]);
  del.onclick = async () => {
    del.disabled = true;
    try {
      const r = await api.del(`/api/clips/${c.id}`);
      close();
      toast(`Deleted. Freed ${fmtBytes(r.freed_bytes)}${r.removed_source ? " (source video removed too)" : ""}`);
      if (r.removed_source && location.hash.startsWith("#/video/")) location.hash = "#/";
      else after && after();
    } catch (e) { toast(e.message, true); del.disabled = false; }
  };
}

async function confirmDeleteVideo(v, after) {
  let p;
  try { p = await api.get(`/api/videos/${v.id}/delete-preview`); } catch (e) { return toast(e.message, true); }
  const del = h("button", { class: "btn danger", style: { borderColor: "rgba(239,68,68,.5)", color: "#fca5a5" } }, `Delete · free ${fmtBytes(p.bytes)}`);
  const close = modal([
    h("h2", {}, "Delete this project?"),
    h("div", { class: "free" }, `"${v.title || v.source}"`,
      h("ul", {},
        h("li", {}, `${p.clips} clip${p.clips === 1 ? "" : "s"}, including saved and posted ones`),
        h("li", {}, "The source video, transcript and covers")),
      h("p", {}, "This can't be undone.")),
    h("div", { class: "foot" }, h("button", { class: "btn", onclick: () => close() }, "Cancel"), del),
  ]);
  del.onclick = async () => {
    del.disabled = true;
    try {
      const r = await api.del(`/api/videos/${v.id}`);
      close();
      toast(`Project deleted. Freed ${fmtBytes(r.freed_bytes)}`);
      after ? after() : route();
    } catch (e) { toast(e.message, true); del.disabled = false; }
  };
}

function openEdit(c, after) {
  const title = h("input", { type: "text", value: c.title });
  const cover = h("input", { type: "text", value: c.cover_text || "", placeholder: "3-6 words, shown big on the cover" });
  const caption = h("textarea", { rows: 3, maxLength: 2200, placeholder: "Text and hashtags to post with the video on TikTok" });
  caption.value = c.caption || "";
  const start = h("input", { type: "number", step: "0.1", value: c.start });
  const end = h("input", { type: "number", step: "0.1", value: c.end });
  const len = h("span", { class: "sub" });
  const showLen = () => (len.textContent = `${fmtTime(+start.value)} → ${fmtTime(+end.value)} · ${(+end.value - +start.value).toFixed(1)}s long`);
  const nudge = (inp, d) => h("button", { class: "btn icon", type: "button", onclick: () => { inp.value = (+inp.value + d).toFixed(1); showLen(); } }, (d > 0 ? "+" : "−") + Math.abs(d));
  start.oninput = end.oninput = showLen;
  showLen();
  const layout = h("select", {}, ...[["auto", "Auto"], ["track", "Follow face"], ["split", "Stream (facecam + game)"], ["fit", "Full frame"]]
    .map(([v, t]) => h("option", { value: v, selected: v === (c.layout || "auto") }, t)));
  const banner = h("input", { type: "checkbox", checked: c.banner });
  const saveBtn = h("button", { class: "btn primary" }, "Save");

  const close = modal([
    h("h2", {}, "Edit clip"),
    h("p", { class: "sub" }, "Changing the cover text, timing, framing or banner re-renders the clip."),
    h("div", { class: "edit-grid" },
      c.video_url ? h("video", { src: c.video_url, controls: true, playsInline: true, poster: c.cover_url || "" }) : h("div", { class: "empty" }, "Not rendered yet"),
      h("div", { class: "fields" },
        h("label", { class: "field" }, "Title", title),
        h("label", { class: "field" }, "Cover text", cover),
        h("label", { class: "field" }, "TikTok caption", caption),
        h("div", { class: "two" },
          h("label", { class: "field" }, "Start (seconds)", h("div", { class: "nudge" }, nudge(start, -0.5), start, nudge(start, 0.5))),
          h("label", { class: "field" }, "End (seconds)", h("div", { class: "nudge" }, nudge(end, -0.5), end, nudge(end, 0.5)))),
        len,
        h("label", { class: "field" }, "Framing", layout),
        h("label", { class: "check" }, banner, "Pin the headline as a banner"))),
    h("div", { class: "foot" }, h("button", { class: "btn", onclick: () => close() }, "Cancel"), saveBtn),
  ], true);

  saveBtn.onclick = async () => {
    saveBtn.disabled = true;
    try {
      const r = await api.patch(`/api/clips/${c.id}`, {
        title: title.value, cover_text: cover.value, caption: caption.value, start: +start.value, end: +end.value, layout: layout.value, banner: banner.checked,
      });
      close();
      toast(r.rerendering ? "Saved. Re-rendering the clip…" : "Saved");
      after && after();
    } catch (e) { toast(e.message, true); saveBtn.disabled = false; }
  };
}

/* ------------------------------------------------------------------ router */

async function route() {
  clearInterval(pollTimer);
  const hash = location.hash || "#/";
  const nav = hash.startsWith("#/library") ? "library" : hash.startsWith("#/settings") ? "settings" : "projects";
  document.querySelectorAll("[data-nav]").forEach((a) => a.classList.toggle("active", a.dataset.nav === nav));
  try {
    const m = hash.match(/^#\/video\/(\d+)/);
    if (m) await viewVideo(+m[1]);
    else if (nav === "library") await viewLibrary();
    else if (nav === "settings") await viewSettings();
    else await viewProjects();
  } catch (e) {
    $("#view").replaceChildren(h("div", { class: "notice error" }, `Couldn't load this page: ${e.message}`));
  }
}

window.addEventListener("hashchange", route);
refreshStatus();
setInterval(refreshStatus, 3000);
route();
