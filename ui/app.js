// CleanSweep page. Python side: app.py (class Api), reached through window.pywebview.api.

const $ = (id) => document.getElementById(id);
const api = () => window.pywebview.api;
const VIEWS = ["welcome", "scanning", "error", "none", "review", "auto", "summary"];

const ui = {
  info: null,       // from api.init()
  overview: null,   // from api.overview() after a scan
  current: 0,       // set shown in review
  group: null,      // that set's details
  keep: null,       // path chosen to keep
  polling: null,
};

// ---------- helpers ----------

function show(view) {
  for (const v of VIEWS) $("v-" + v).hidden = v !== view;
  ui.view = view;
}

function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) n.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids) if (kid != null) n.append(kid);
  return n;
}

function size(n) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return i === 0 ? `${n} B` : `${n.toFixed(n < 10 ? 1 : 0)} ${units[i]}`;
}

function date(ts, withTime = true) {
  if (!ts) return "unknown";
  const d = new Date(ts * 1000);
  const p = (x) => String(x).padStart(2, "0");
  const day = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
  return withTime ? `${day} ${p(d.getHours())}:${p(d.getMinutes())}` : day;
}

function secs(s) {
  s = Math.round(s);
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, r = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`;
}

function plural(n, one, many = one + "s") { return `${n} ${n === 1 ? one : many}`; }
const copies = (n) => plural(n, "copy", "copies");

let toastTimer;
function toast(text) {
  const t = $("toast");
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 5000);
}

function mode() { return document.querySelector("input[name=mode]:checked").value; }
function dry() { return $("dry").checked; }

// ---------- start ----------

window.addEventListener("pywebviewready", async () => {
  const info = ui.info = await api().init();
  $("folder").value = info.folder;
  document.querySelector(`input[name=mode][value=${info.mode === "auto" ? "auto" : "review"}]`).checked = true;
  $("allfiles").checked = info.all_files;
  $("similar").checked = info.similar;
  $("similar").disabled = !info.can_similar;
  const missing = [];
  if (!info.pillow) missing.push("Pillow (photo previews, dates, look-alike photos)");
  if (!info.opencv) missing.push("OpenCV (video previews, look-alike videos)");
  if (missing.length) {
    $("missing-libs").hidden = false;
    $("missing-libs").textContent = "Not installed, so switched off: " + missing.join("; ") +
      ". Identical files are still found.";
  }
  show("welcome");
  if (info.selftest) {
    // Passes only if the page laid out and its image loaded: a missing ui/ file shows up here.
    const img = document.querySelector(".brand img");
    if (!img.complete) await new Promise((done) => { img.onload = img.onerror = done; });
    const loaded = img.naturalWidth > 0;
    // The viewer: a picture loaded through the app's file server, as the viewer loads photos.
    const probe = el("img", { src: await api().selftest_media_url() });
    await new Promise((done) => { probe.onload = probe.onerror = done; });
    api().selftest_done(loaded && document.querySelector(".brand span").offsetWidth > 0, probe.naturalWidth > 0);
  }
});

window.addEventListener("error", async (e) => {
  try {
    const log = await api().report_error(`${e.message} at ${e.filename}:${e.lineno}`);
    toast(`Something went wrong. Details were saved to ${log}`);
  } catch { /* the page is still loading */ }
});

// ---------- folder and scan ----------

$("browse").addEventListener("click", async () => {
  const got = await api().pick_folder($("folder").value);
  if (got) $("folder").value = got;
});

$("folder-form").addEventListener("submit", (e) => { e.preventDefault(); startScan(); });
$("retry").addEventListener("click", startScan);
$("sum-rescan").addEventListener("click", startScan);

async function startScan() {
  const r = await api().scan($("folder").value.trim(), mode(), $("allfiles").checked, $("similar").checked);
  if (!r.ok) { toast(r.error); $("folder").focus(); return; }
  $("toast").hidden = true;
  await api().set_dry_run(dry());
  $("scan").disabled = true;
  $("scan-stage").textContent = "Listing files…";
  $("scan-count").textContent = "";
  $("scan-bar").querySelector("span").style.width = "0";
  show("scanning");
  clearInterval(ui.polling);
  ui.polling = setInterval(poll, 150);
}

async function poll() {
  const s = await api().status();
  if (s.state === "scanning") {
    $("scan-stage").textContent = `${s.stage}…`;
    const pct = s.total ? Math.round(100 * s.done / s.total) : 0;
    $("scan-bar").querySelector("span").style.width = pct + "%";
    $("scan-bar").setAttribute("aria-valuenow", pct);
    $("scan-count").textContent = s.total ? `${s.done} of ${s.total}` : "";
    return;
  }
  clearInterval(ui.polling);
  $("scan").disabled = false;
  if (s.state === "error") {
    $("error-text").textContent = s.error;
    $("error-log").textContent = "%LOCALAPPDATA%\\CleanSweep\\error.log";
    show("error");
    return;
  }
  await loadOverview();
  if (!ui.overview.sets.length) {
    $("none-text").textContent = `Checked ${plural(ui.overview.files, "file")} in ${plural(ui.overview.folders, "subfolder")}. ` +
      "Every photo and video appears only once.";
    show("none");
    return;
  }
  ui.current = 0;
  showResults();
}

async function loadOverview() { ui.overview = await api().overview(); }

function showResults() {
  if (mode() === "auto") renderAuto(); else openSet(firstOpenSet(ui.current));
}

function firstOpenSet(from) {
  const sets = ui.overview.sets;
  for (let i = from; i < sets.length; i++) if (sets[i].live && !sets[i].result) return i;
  return Math.min(from, sets.length - 1);
}

// ---------- options that change results ----------

document.querySelectorAll("input[name=mode]").forEach((r) => r.addEventListener("change", () => {
  if (ui.overview && ["review", "auto", "summary"].includes(ui.view)) showResults();
}));

$("dry").addEventListener("change", async () => {
  $("live-banner").hidden = dry();
  await api().set_dry_run(dry());
  if (ui.overview) {
    await loadOverview();
    if (["review", "auto"].includes(ui.view)) showResults();
  }
  updateMergeButtons();
});

function updateMergeButtons() {
  const live = !dry();
  $("merge").textContent = live ? "Merge" : "Merge (dry run)";
  $("merge").classList.toggle("danger", live);
  $("apply-all").classList.toggle("danger", live);
}

// ---------- review ----------

function renderSetList() {
  const o = ui.overview;
  $("sets-head").textContent = `${plural(o.sets.length, "set")} · ${size(o.exact_bytes)} in identical copies`;
  const list = $("set-list");
  list.replaceChildren();
  o.sets.forEach((s) => {
    const what = `${s.kind === "exact" ? "Identical" : "Look-alike"} ${s.media === "video" ? "videos" : s.media === "image" ? "photos" : "files"} · ${s.first}`;
    const status = s.result === "merged" ? (dry() ? "Would merge" : "Merged") : s.result === "skipped" ? "Skipped" : !s.live ? "Done" : "";
    const btn = el("button", { type: "button", "aria-current": s.index === ui.current ? "true" : "false",
                               onclick: () => openSet(s.index) },
      el("span", { class: "n", text: `Set ${s.index + 1}` }),
      el("span", { class: "st" + (s.result === "merged" ? " merged" : ""), text: status }),
      el("span", { class: "what", text: what }),
      el("span", { class: "subs", text: s.subs.join(", ") }));
    list.append(el("li", { class: s.live ? "" : "gone" }, btn));
  });
  list.querySelector("[aria-current=true]")?.scrollIntoView({ block: "nearest" });
}

async function openSet(i) {
  ui.current = i;
  const g = ui.group = await api().group(i);
  show("review");
  renderSetList();
  const live = g.files.length >= 2;
  $("set-title").textContent = `Set ${i + 1} of ${ui.overview.sets.length}`;
  $("set-note").textContent = live ? g.note : "Already handled: only one copy is left here.";
  $("set-tag").textContent = g.kind === "exact" ? "Identical" : "Look-alike: check before merging";
  $("set-tag").className = "tag" + (g.kind === "similar" ? " similar" : "");
  ui.keep = g.files.find((f) => f.suggested)?.path;

  const cards = $("cards");
  cards.replaceChildren();
  g.files.forEach((f, n) => cards.append(card(f, n)));
  markKeeper();
  for (const b of ["merge", "skip"]) $(b).disabled = !live;
  $("back").disabled = i === 0;
  updateMergeButtons();
  cards.scrollTop = 0;
}

function card(f, n) {
  const img = el("div", { class: "preview", text: "Loading preview…" });
  api().thumb(f.path).then((url) => {
    img.textContent = "";
    if (url) img.append(el("img", { src: url, alt: `Preview of ${f.name}` }));
    else img.textContent = f.kind === "video" ? "Video: no preview" : "No preview";
    if (f.duration) img.append(el("span", { class: "len", text: secs(f.duration) }));
  });

  const radio = el("input", { type: "radio", name: "keep", value: f.path, "aria-label": `Keep ${f.rel}` });
  radio.addEventListener("change", () => { ui.keep = f.path; markKeeper(); });

  const facts = el("dl", { class: "facts" });
  const fact = (k, v, cls) => { facts.append(el("dt", { text: k }), el("dd", { class: cls, text: v })); };
  fact("Size", size(f.size));
  if (f.width) fact("Resolution", `${f.width} × ${f.height}${f.bars ? (f.kind === "video" ? " with black bars" : " with a border") : ""}${f.cropped ? ", cropped" : ""}${f.sharpest ? ", sharpest" : ""}`,
                    f.sharpest ? "best" : null);
  if (f.duration) fact("Length", secs(f.duration));
  fact("Taken", date(f.taken));
  if (f.camera) fact("Camera", f.camera);
  fact("Modified", date(f.mtime));
  fact("Folder age", `oldest item ${date(f.sub_date, false)}`);

  const stop = (fn) => (e) => { e.stopPropagation(); fn(); };
  img.title = "View";
  img.addEventListener("click", stop(() => openViewer(n)));
  const c = el("div", { class: "card", "data-path": f.path },
    img,
    el("label", { class: "pick" }, radio, `${n + 1}. Keep this`,
       el("span", { class: "fate", text: "" })),
    el("div", { class: "from" },
      el("span", { class: "from-label", text: "Subfolder" }),
      el("span", { class: "from-name", text: f.sub }),
      f.oldest_sub ? el("span", { class: "badge", text: "Oldest" }) : null),
    el("div", { class: "inner", title: f.rel, text: f.inner }),
    facts,
    el("div", { class: "card-actions" },
      el("button", { type: "button", class: "btn small", text: "View", onclick: stop(() => openViewer(n)) }),
      el("button", { type: "button", class: "btn small", text: "Show in folder", onclick: stop(() => api().show_in_folder(f.path)) })));
  c.addEventListener("click", (e) => { if (e.target === c || facts.contains(e.target)) radio.click(); });
  return c;
}

function markKeeper() {
  const live = ui.group.files.length >= 2;
  document.querySelectorAll("#cards .card").forEach((c) => {
    const keep = c.dataset.path === ui.keep;
    c.querySelector("input").checked = keep;
    c.classList.toggle("keep", keep && live);
    c.classList.toggle("moves", !keep && live);
    c.querySelector(".fate").textContent = !live ? "" : keep ? "Stays" : "Goes to the Recycle Bin";
  });
}

async function merge() {
  if (!ui.group || ui.group.files.length < 2 || !ui.keep) return;
  $("merge").disabled = true;
  const r = await api().merge(ui.current, ui.keep);
  if (!r.ok) { toast(r.error); $("merge").disabled = false; return; }
  await loadOverview();
  next();
}

async function skip() {
  if (!ui.group || ui.group.files.length < 2) return;
  await api().skip(ui.current);
  await loadOverview();
  next();
}

function next() {
  const sets = ui.overview.sets;
  for (let i = ui.current + 1; i < sets.length; i++) if (sets[i].live && !sets[i].result) return openSet(i);
  showSummary();
}

$("merge").addEventListener("click", merge);
$("skip").addEventListener("click", skip);
$("back").addEventListener("click", () => { if (ui.current > 0) openSet(ui.current - 1); });
$("finish").addEventListener("click", showSummary);

document.addEventListener("keydown", (e) => {
  if (ui.view !== "review" || e.ctrlKey || e.altKey || e.metaKey || $("updates").open || $("viewer").open) return;
  const tag = e.target.tagName;
  if (tag === "INPUT" && e.target.type === "text") return;
  if (e.key === "Enter" && tag !== "BUTTON") { e.preventDefault(); merge(); }
  else if (e.key === "s" || e.key === "S") skip();
  else if (e.key === "b" || e.key === "B") { if (ui.current > 0) openSet(ui.current - 1); }
  else if (e.key === "v" || e.key === "V") {
    const n = ui.group.files.findIndex((f) => f.path === ui.keep);
    openViewer(Math.max(0, n));
  }
  else if (/^[1-9]$/.test(e.key)) {
    const f = ui.group.files[Number(e.key) - 1];
    if (f) { ui.keep = f.path; markKeeper(); }
  }
});

// ---------- viewer ----------
// Shows a set's copies full-window: one at a time, or two side by side. Zoom and position are kept as a share of
// the picture (z: 1 = fit to the box; cx, cy: the point at the box's centre, 0-1), so both panes show the same spot
// at the same size even when the copies have different resolutions.

const viewer = { compare: false, a: 0, b: 1, z: 1, cx: 0.5, cy: 0.5, panes: [] };
const ZOOM_MAX = 8;  // at most 8 screen pixels per photo pixel

function openViewer(i) {
  if (!ui.group || !ui.group.files.length) return;
  viewer.a = i;
  viewer.compare = false;
  resetZoom();
  if (!$("viewer").open) $("viewer").showModal();
  renderViewer();
}

function resetZoom() { viewer.z = 1; viewer.cx = viewer.cy = 0.5; }

function wrap(i) { const n = ui.group.files.length; return ((i % n) + n) % n; }

// The other pane's copy: the next one along that isn't the first pane's.
function stepOther(i, by, other) { let j = wrap(i + by); if (j === other) j = wrap(j + by); return j; }

function renderViewer() {
  const files = ui.group.files;
  const many = files.length > 1;
  if (viewer.compare && !many) viewer.compare = false;
  if (viewer.compare && viewer.b === viewer.a) viewer.b = stepOther(viewer.a, 1, viewer.a);
  const f = files[viewer.a];
  $("v-compare").hidden = !many;
  $("v-compare").setAttribute("aria-pressed", viewer.compare ? "true" : "false");
  $("v-prev").hidden = $("v-next").hidden = !many || viewer.compare;
  $("v-keep").hidden = !many || viewer.compare;
  $("v-open").hidden = viewer.compare;
  if (viewer.compare) {
    $("v-name").textContent = "Side by side";
    $("v-where").textContent = "Zooming and moving apply to both";
    $("v-count").textContent = "";
  } else {
    $("v-name").textContent = f.name;
    $("v-where").textContent = `${f.sub}\\${f.inner}`;
    $("v-count").textContent = many ? `${viewer.a + 1} of ${files.length}` : "";
  }
  markViewerKeep();
  $("v-hint").textContent = [
    viewer.compare ? "Arrows change the right copy, Shift+arrows the left." : many ? "Arrows switch copies." : "",
    "Scroll to zoom, drag to move, double-click for 100%.",
    many && !viewer.compare ? "C compares side by side." : "",
    f.kind === "video" ? "Space plays." : "", "Esc closes."].filter(Boolean).join(" ");

  const idx = viewer.compare ? [viewer.a, viewer.b] : [viewer.a];
  viewer.panes = idx.map((i, side) => makePane(i, side));
  $("v-panes").replaceChildren(...viewer.panes.map((p) => p.el));
  viewer.panes.forEach(loadPane);
  markViewerKeep();
  updateZoomLabel();
}

function makePane(i, side) {
  const f = ui.group.files[i];
  const box = el("div", { class: "v-box" }, el("p", { class: "v-msg", text: "Loading…" }));
  const pane = { i, side, f, box, media: null, nw: 0, nh: 0, el: null };
  if (viewer.compare) {
    const move = (by) => () => {
      if (side === 0) viewer.a = stepOther(viewer.a, by, viewer.b); else viewer.b = stepOther(viewer.b, by, viewer.a);
      renderViewer();
    };
    const keep = el("button", { type: "button", class: "btn small", "data-path": f.path,
                                onclick: () => { ui.keep = f.path; markKeeper(); markViewerKeep(); } });
    pane.el = el("section", { class: "v-pane", "aria-label": `${side ? "Right" : "Left"}: ${f.name}` },
      el("div", { class: "v-pane-head" },
        el("button", { type: "button", class: "btn small icon", "aria-label": "Previous copy", text: "‹", onclick: move(-1) }),
        el("div", { class: "v-title" }, el("span", { class: "v-name", text: `${i + 1}. ${f.name}` }),
          el("span", { class: "v-where", text: `${f.sub}\\${f.inner}` })),
        el("button", { type: "button", class: "btn small icon", "aria-label": "Next copy", text: "›", onclick: move(1) }),
        keep),
      box);
  } else {
    pane.el = el("section", { class: "v-pane", "aria-label": f.name }, box);
  }
  attachPanZoom(pane);
  return pane;
}

async function loadPane(pane) {
  const { f, box } = pane;
  const m = await api().media(f.path);
  if (!viewer.panes.includes(pane) || !$("viewer").open) return;  // moved on while loading
  if (!m.ok) { box.replaceChildren(viewerMessage("Can't show this file", m.error, f)); return; }
  const cantShow = () => { pane.media = null; box.replaceChildren(viewerMessage(
    m.video ? "This video can't play here" : "This photo can't be shown here",
    m.video ? "Its video format is an older one that CleanSweep can't play. Phone and camera videos play here. " +
      "Windows can open this one." : "Windows can open it.", f)); };
  let media;
  if (m.video) {
    if (!m.playable) { cantShow(); return; }
    media = el("video", { src: m.url, controls: "", playsinline: "", "aria-label": f.name });
    if (pane.side === 0) media.autoplay = true;
    media.addEventListener("loadedmetadata", () => { pane.nw = media.videoWidth; pane.nh = media.videoHeight; layoutViewer(); });
    syncVideo(media);
  } else {
    media = el("img", { src: m.url, alt: f.name, draggable: "false" });
    media.addEventListener("load", () => { pane.nw = media.naturalWidth; pane.nh = media.naturalHeight; layoutViewer(); });
  }
  media.addEventListener("error", cantShow);
  media.style.visibility = "hidden";  // until its size is known and it's placed
  pane.media = media;
  box.replaceChildren(media);
}

// Place every pane's picture for the shared zoom and centre.
function layoutViewer() {
  for (const p of viewer.panes) {
    if (!p.media || !p.nw) continue;
    const W = p.box.clientWidth, H = p.box.clientHeight;
    if (!W || !H) continue;
    p.fit = Math.min(W / p.nw, H / p.nh);
    const s = p.fit * viewer.z;
    const w = p.nw * s, h = p.nh * s;
    // Keep the picture covering the box where it can: centred when smaller, edges never pulled inside when bigger.
    const cx = w <= W ? 0.5 : Math.min(Math.max(viewer.cx, W / 2 / w), 1 - W / 2 / w);
    const cy = h <= H ? 0.5 : Math.min(Math.max(viewer.cy, H / 2 / h), 1 - H / 2 / h);
    Object.assign(p, { W, H, w, h, ccx: cx, ccy: cy, scale: s });
    p.media.style.width = `${p.nw}px`;
    p.media.style.height = `${p.nh}px`;
    p.media.style.transform = `translate(${W / 2 - cx * w}px, ${H / 2 - cy * h}px) scale(${s})`;
    p.media.style.visibility = "";
    p.box.classList.toggle("can-pan", w > W + 1 || h > H + 1);
  }
  // Positions past an edge are pulled back, so the next drag starts from what is on screen.
  const p0 = viewer.panes.find((p) => p.scale);
  if (p0) { viewer.cx = p0.ccx; viewer.cy = p0.ccy; }
  updateZoomLabel();
}

function zoomLimit() {
  const p0 = viewer.panes.find((p) => p.fit);
  return p0 ? Math.max(1, ZOOM_MAX / p0.fit) : ZOOM_MAX;
}

function updateZoomLabel() {
  const p0 = viewer.panes.find((p) => p.scale);
  $("v-pct").textContent = p0 ? `${Math.round(p0.scale * 100)}%` : "";
  $("v-out").disabled = $("v-fit").disabled = viewer.z <= 1.0001;
  $("v-in").disabled = viewer.z >= zoomLimit() - 0.0001;
}

// Zoom to z, keeping the point at (mx, my) in pane p where it is (the box's centre if no point is given).
function zoomTo(z, p = viewer.panes.find((q) => q.scale), mx, my) {
  z = Math.min(Math.max(z, 1), zoomLimit());
  if (p && p.scale) {
    if (mx === undefined) { mx = p.W / 2; my = p.H / 2; }
    const fx = p.ccx + (mx - p.W / 2) / p.w;
    const fy = p.ccy + (my - p.H / 2) / p.h;
    const s = p.fit * z;
    viewer.cx = fx - (mx - p.W / 2) / (p.nw * s);
    viewer.cy = fy - (my - p.H / 2) / (p.nh * s);
  }
  viewer.z = z;
  layoutViewer();
}

function actualSize(p = viewer.panes.find((q) => q.fit), mx, my) { if (p) zoomTo(1 / p.fit, p, mx, my); }

function attachPanZoom(pane) {
  const box = pane.box;
  box.addEventListener("wheel", (e) => {
    if (!pane.scale) return;
    e.preventDefault();
    const r = box.getBoundingClientRect();
    zoomTo(viewer.z * Math.exp(-e.deltaY * 0.0015), pane, e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  box.addEventListener("dblclick", (e) => {
    const r = box.getBoundingClientRect();
    if (!pane.scale || pane.media.tagName === "VIDEO" && e.clientY > r.bottom - 56) return;  // the video's controls
    if (viewer.z > 1.0001) { resetZoom(); layoutViewer(); } else actualSize(pane, e.clientX - r.left, e.clientY - r.top);
  });
  let drag = null;
  box.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || !pane.scale || !box.classList.contains("can-pan")) return;
    const r = box.getBoundingClientRect();
    if (pane.media.tagName === "VIDEO" && e.clientY > r.bottom - 56) return;  // the video's own controls
    drag = { x: e.clientX, y: e.clientY, cx: viewer.cx, cy: viewer.cy };
    box.setPointerCapture(e.pointerId);
    box.classList.add("panning");
  });
  box.addEventListener("pointermove", (e) => {
    if (!drag) return;
    viewer.cx = drag.cx - (e.clientX - drag.x) / pane.w;
    viewer.cy = drag.cy - (e.clientY - drag.y) / pane.h;
    layoutViewer();
  });
  const end = () => { drag = null; box.classList.remove("panning"); };
  box.addEventListener("pointerup", end);
  box.addEventListener("pointercancel", end);
}

// Side by side, the two videos play, pause and seek together.
function syncVideo(v) {
  const others = () => viewer.panes.map((p) => p.media).filter((m) => m && m !== v && m.tagName === "VIDEO");
  v.addEventListener("play", () => { if (!viewer.syncing) others().forEach((o) => { if (o.paused) o.play().catch(() => {}); }); });
  v.addEventListener("pause", () => { if (!viewer.syncing) others().forEach((o) => { if (!o.paused) o.pause(); }); });
  v.addEventListener("seeked", () => {
    if (viewer.syncing) return;
    viewer.syncing = true;
    others().forEach((o) => { if (Math.abs(o.currentTime - v.currentTime) > 0.25) o.currentTime = v.currentTime; });
    setTimeout(() => { viewer.syncing = false; }, 300);
  });
}

function viewerMessage(title, text, f) {
  return el("div", { class: "v-msg" }, el("b", { text: title }), text,
    el("div", {}, el("button", { type: "button", class: "btn", text: "Open with Windows",
      onclick: () => api().open_file(f.path) })));
}

function markViewerKeep() {
  const f = ui.group.files[viewer.a];
  const kept = f && f.path === ui.keep;
  $("v-keep").setAttribute("aria-pressed", kept ? "true" : "false");
  $("v-keep").textContent = kept ? "Keeping this" : "Keep this";
  document.querySelectorAll(".v-pane-head [data-path]").forEach((b) => {
    const k = b.dataset.path === ui.keep;
    b.setAttribute("aria-pressed", k ? "true" : "false");
    b.textContent = k ? "Keeping" : "Keep";
  });
}

function stepViewer(by, left) {
  if (viewer.compare) {
    if (left) viewer.a = stepOther(viewer.a, by, viewer.b); else viewer.b = stepOther(viewer.b, by, viewer.a);
  } else {
    viewer.a = wrap(viewer.a + by);
  }
  renderViewer();
}

function toggleCompare() {
  if (ui.group.files.length < 2) return;
  viewer.compare = !viewer.compare;
  if (viewer.compare) {
    // Compare against the copy that would be kept, or the next one if this is it.
    const k = ui.group.files.findIndex((f) => f.path === ui.keep);
    viewer.b = k >= 0 && k !== viewer.a ? k : stepOther(viewer.a, 1, viewer.a);
  }
  renderViewer();
}

$("v-prev").addEventListener("click", () => stepViewer(-1));
$("v-next").addEventListener("click", () => stepViewer(1));
$("v-in").addEventListener("click", () => zoomTo(viewer.z * 1.25));
$("v-out").addEventListener("click", () => zoomTo(viewer.z / 1.25));
$("v-fit").addEventListener("click", () => { resetZoom(); layoutViewer(); });
$("v-actual").addEventListener("click", () => actualSize());
$("v-compare").addEventListener("click", toggleCompare);
$("v-close").addEventListener("click", () => $("viewer").close());
$("v-open").addEventListener("click", () => api().open_file(ui.group.files[viewer.a].path));
$("v-keep").addEventListener("click", () => {
  ui.keep = ui.group.files[viewer.a].path;
  markKeeper();
  markViewerKeep();
});
$("viewer").addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.altKey || e.metaKey) return;
  if (e.target.tagName === "VIDEO" && (e.key === "ArrowLeft" || e.key === "ArrowRight")) return;  // its own seeking
  const k = e.key;
  if (k === "ArrowLeft" || k === "ArrowRight") { e.preventDefault(); stepViewer(k === "ArrowLeft" ? -1 : 1, e.shiftKey); }
  else if (k === "+" || k === "=") { e.preventDefault(); zoomTo(viewer.z * 1.25); }
  else if (k === "-" || k === "_") { e.preventDefault(); zoomTo(viewer.z / 1.25); }
  else if (k === "0") { resetZoom(); layoutViewer(); }
  else if (k === "1") actualSize();
  else if (k === "c" || k === "C") toggleCompare();
  else if (k === " " && e.target.tagName !== "BUTTON" && e.target.tagName !== "VIDEO") {
    const vids = viewer.panes.map((p) => p.media).filter((m) => m && m.tagName === "VIDEO");
    if (vids.length) { e.preventDefault(); const play = vids[0].paused; vids.forEach((v) => (play ? v.play() : v.pause())); }
  }
});
window.addEventListener("resize", () => { if ($("viewer").open) layoutViewer(); });
$("viewer").addEventListener("close", () => {
  $("v-panes").replaceChildren();  // stops any playing video
  viewer.panes = [];
  const path = ui.group?.files[viewer.a]?.path;
  if (path) document.querySelector(`#cards .card[data-path="${CSS.escape(path)}"]`)?.scrollIntoView({ block: "nearest" });
});

// ---------- automatic ----------

function renderAuto() {
  const o = ui.overview;
  show("auto");
  const left = o.sets.filter((s) => s.kind === "exact" && s.live && !s.result);
  $("auto-title").textContent = `${plural(o.exact_copies, "identical copy", "identical copies")} in ${plural(o.exact_sets, "set")}`;
  $("auto-note").textContent = (o.similar_sets ? `${plural(o.similar_sets, "look-alike set")} are listed too but never merged here: use Review each set for those. ` : "") +
    `Kept copies are in the oldest subfolder.`;
  const btn = $("apply-all");
  btn.textContent = dry() ? "Preview removing them (dry run)" : `Send ${copies(o.exact_copies)} to the Recycle Bin`;
  btn.disabled = !left.length;
  updateMergeButtons();

  const list = $("auto-list");
  list.replaceChildren();
  o.sets.forEach(async (s) => {
    const li = el("li");
    list.append(li);
    const g = await api().group(s.index);
    const files = g.files;
    const head = el("div", { class: "head" },
      el("span", { class: "tag" + (s.kind === "similar" ? " similar" : ""), text: s.kind === "exact" ? "Identical" : "Look-alike" }),
      el("span", { class: "dim", text: g.note || "Already handled" }),
      s.result ? el("span", { class: "done", text: s.result === "merged" ? (dry() ? "Would merge" : "Merged") : "Skipped" }) : null);
    const ul = el("ul");
    const decided = g.result && g.result.action === "merged" ? g.result.keep : null;
    files.forEach((f, n) => {
      const keep = decided ? f.path === decided : s.kind === "exact" ? n === 0 : f.suggested;
      const role = s.kind === "exact" ? (keep ? "Keep" : "Move") : (keep ? "Suggested" : "Check");
      ul.append(el("li", {}, el("span", { class: "role" + (keep ? " keep" : ""), text: role }),
        el("span", {}, el("b", { text: f.sub }), "\\" + f.inner, el("span", { class: "dim", text: `  ${size(f.size)}` }))));
    });
    li.append(head, ul);
  });
}

$("apply-all").addEventListener("click", async () => {
  const o = ui.overview;
  if (!dry() && !confirm(`Send ${o.exact_copies} identical copies to the Recycle Bin?`)) return;
  const r = await api().merge_all_exact();
  if (!r.ok) { toast(r.error); return; }
  await loadOverview();
  showSummary();
});

// ---------- summary ----------

async function showSummary() {
  const s = await api().summary();
  show("summary");
  const moved = copies(s.moved);
  $("sum-title").textContent = s.dry ? `Would remove ${moved} (${size(s.freed)})` : `Removed ${moved} (${size(s.freed)})`;
  const skipped = s.skipped ? ` ${plural(s.skipped, "set")} skipped.` : "";
  const aside = s.moved - s.recycled;
  $("sum-text").textContent = s.dry
    ? `Dry run: nothing was removed. ${plural(s.merged, "set")} merged.${skipped} Switch off Dry run to do it for real.`
    : s.moved
      ? (s.recycled ? `They're in the Recycle Bin, so any of them can be restored. The space is freed when you empty it.` : "") +
        (aside ? ` ${copies(aside)} ${aside === 1 ? "was" : "were"} on a drive without a Recycle Bin, so ${aside === 1 ? "it's" : "they're"} in ${s.trash}: delete that folder once you've checked ${aside === 1 ? "it" : "them"}.` : "") +
        skipped
      : `Nothing has been merged yet.${skipped}`;
  $("open-bin").hidden = s.dry || !s.recycled;
  $("open-bin").onclick = () => api().open_recycle_bin();
  $("open-trash").hidden = s.dry || !s.trash_exists;
  $("open-trash").onclick = () => api().open_folder(s.trash);
  $("sum-log").textContent = s.lines.join("\n") || "Nothing done yet.";
  $("sum-back").hidden = !ui.overview || !ui.overview.sets.length;
  $("main").focus();
}

$("sum-back").addEventListener("click", () => {
  if (mode() === "auto") renderAuto(); else openSet(firstOpenSet(0));
});

// ---------- updates ----------

const up = { view: null, poll: null, later: false };

async function refreshUpdates() {
  const v = up.view = await api().update_view();
  $("ver").textContent = v.available ? `v${v.current} · update` : `v${v.current}`;
  $("ver").classList.toggle("has-update", v.available);
  $("ver").setAttribute("aria-label", `Version ${v.current}${v.available ? `, update to ${v.latest} available` : ""}: updates`);

  // The bar: only when a newer version is known and you haven't said "Later" this session.
  const bar = $("update-bar");
  bar.hidden = !v.available || up.later || v.state === "installing";
  $("update-bar-text").textContent = `CleanSweep ${v.latest} is available.`;
  $("update-bar-go").textContent = v.can_install ? "Update now" : "Get it on GitHub";

  // The dialog.
  $("up-current").textContent = `You have CleanSweep ${v.current}.`;
  $("up-auto").checked = v.auto;
  const status = $("up-status");
  const pct = Math.round(100 * v.progress);
  status.className = v.state === "error" ? "danger-text" : "";
  status.textContent =
    v.state === "checking" ? "Checking GitHub for a newer version…" :
    v.state === "downloading" ? `Downloading ${v.latest}… ${pct}%` :
    v.state === "installing" ? `Installing ${v.latest}. CleanSweep closes now and opens again when it's done.` :
    v.state === "error" ? v.error :
    v.available ? `Version ${v.latest} is available${v.size ? ` (${size(v.size)})` : ""}.` :
    v.checked ? `You're up to date. Last checked ${date(v.checked)}.` :
    "Not checked yet.";
  $("up-bar").hidden = v.state !== "downloading";
  $("up-bar").querySelector("span").style.width = pct + "%";
  $("up-notes").hidden = !v.available || !v.notes;
  $("up-notes").textContent = v.notes;
  const go = $("up-go");
  go.hidden = !v.available;
  go.textContent = v.can_install ? `Update to ${v.latest}` : "Open the release page";
  const busy = ["checking", "downloading", "installing"].includes(v.state);
  go.disabled = $("up-check").disabled = busy;

  clearTimeout(up.poll);
  if (busy) up.poll = setTimeout(refreshUpdates, 300);
}

async function installUpdate() {
  if (!up.view) return;
  if (!up.view.can_install) { api().open_release_page(); return; }
  if (!$("updates").open) $("updates").showModal();
  const r = await api().update_install();
  if (!r.ok) { toast(r.error); return; }
  refreshUpdates();
}

$("ver").addEventListener("click", () => { $("updates").showModal(); refreshUpdates(); });
$("up-close").addEventListener("click", () => $("updates").close());
$("up-check").addEventListener("click", async () => { setTimeout(refreshUpdates, 50); await api().update_check(); refreshUpdates(); });
$("up-auto").addEventListener("change", async () => { await api().update_set_auto($("up-auto").checked); });
$("up-go").addEventListener("click", installUpdate);
$("update-bar-go").addEventListener("click", installUpdate);
$("update-bar-more").addEventListener("click", () => { $("updates").showModal(); refreshUpdates(); });
$("update-bar-later").addEventListener("click", () => { up.later = true; $("update-bar").hidden = true; });

// The start-up check runs in Python a few seconds after launch; pick up its answer.
window.addEventListener("pywebviewready", () => {
  refreshUpdates();
  setTimeout(refreshUpdates, 6000);
});
