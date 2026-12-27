import "@fontsource-variable/inter";
import "./style.css";
import { analyze } from "./analyze.js";
import { campaignAgent } from "./agent.js";
import { watchVideo, renderReview } from "./aiReview.js";
import {
  createIcons,
  PanelsTopLeft,
  FolderClosed,
  CircleHelp,
  Upload,
  Pencil,
  Download,
  Play,
  Pause,
  VolumeX,
  Volume2,
  Maximize,
  Film,
  SkipBack,
  SkipForward,
  ScanLine,
  Info,
  Cpu,
  X,
  ArrowUpRight,
  Check,
  Lightbulb,
  Bot,
} from "lucide";
const icons = {
  PanelsTopLeft,
  FolderClosed,
  CircleHelp,
  Upload,
  Pencil,
  Download,
  Play,
  Pause,
  VolumeX,
  Volume2,
  Maximize,
  Film,
  SkipBack,
  SkipForward,
  ScanLine,
  Info,
  Cpu,
  X,
  ArrowUpRight,
  Check,
  Lightbulb,
  Bot,
};
const draw = () => createIcons({ icons });
const $ = (id) => document.getElementById(id);
const video = $("video");
const sample = {
  name: "Sola — Citrus Rush",
  url: "./sola.mp4",
  format: "MP4",
  poster: "./sola.jpg",
};
const originals = [
  sample,
  {
    name: "Orbit — No. 01",
    url: "./orbit.mp4",
    format: "MP4",
    poster: "./orbit.jpg",
  },
  {
    name: "Luma — Rose Dew",
    url: "./luma.mp4",
    format: "MP4",
    poster: "./luma.jpg",
  },
];
const library = [...originals];
let current,
  controller,
  raf,
  dragging = false;
const two = (n) => String(n).padStart(2, "0");
function clock(t, detail = false) {
  t = Number.isFinite(t) ? Math.max(0, t) : 0;
  const fraction = Math.floor(t * 100) % 100;
  return (
    two(Math.floor(t / 60)) +
    ":" +
    two(Math.floor(t % 60)) +
    (detail && fraction ? "." + two(fraction) : "")
  );
}
const duration = () =>
  Number.isFinite(video.duration)
    ? video.duration
    : current?.data?.duration || 0;
function update() {
  const t = video.currentTime,
    percent = (100 * t) / (duration() || 1);
  $("time").textContent = clock(t);
  $("seek").value = t;
  $("elapsed").style.width = percent + "%";
  $("playhead").style.left = percent + "%";
  const shot = current?.data?.shots.findLastIndex((s) => s.t <= t + 0.001);
  for (const el of $("strip").children)
    el.classList.toggle("active", String(shot) === el.dataset.index);
}
function loop() {
  update();
  if (!video.paused) raf = requestAnimationFrame(loop);
}
function jump(t, stop = true) {
  if (stop) video.pause();
  if (video.readyState)
    video.currentTime = Math.max(0, Math.min(t, duration()));
  update();
}
function syncPlay() {
  $("player").classList.toggle("playing", !video.paused);
  $("play").setAttribute("aria-label", video.paused ? "Play" : "Pause");
  cancelAnimationFrame(raf);
  loop();
}
video.onplay = video.onpause = syncPlay;
video.onseeked = video.ontimeupdate = update;
function toggle() {
  if (video.paused) video.play().catch(() => {});
  else video.pause();
}
$("play").onclick = $("center").onclick = video.onclick = toggle;
$("sound").onclick = () => {
  video.muted = !video.muted;
  $("sound").classList.toggle("audible", !video.muted);
  $("sound").setAttribute("aria-label", video.muted ? "Unmute" : "Mute");
};
$("speed").onclick = () => {
  const rates = [1, 1.25, 1.5, 2, 0.5];
  video.playbackRate =
    rates[(rates.indexOf(video.playbackRate) + 1) % rates.length];
  $("speed").textContent = video.playbackRate + "×";
};
$("full").onclick = async () => {
  if (document.fullscreenElement) await document.exitFullscreen();
  else if ($("player").requestFullscreen) await $("player").requestFullscreen();
  else video.webkitEnterFullscreen?.();
};
$("seek").oninput = (e) => jump(Number(e.target.value), false);
$("prev").onclick = () =>
  jump(
    current.data?.shots.findLast((s) => s.t < video.currentTime - 0.1)?.t ?? 0,
  );
$("next").onclick = () =>
  jump(current.data?.shots.find((s) => s.t > video.currentTime + 0.05)?.t ?? 0);
document.addEventListener("keydown", (e) => {
  if ($("modal").open || $("desk").hidden || e.target.closest("button,input"))
    return;
  if (e.code === "Space") {
    e.preventDefault();
    toggle();
  }
  if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
    e.preventDefault();
    jump(video.currentTime + (e.key === "ArrowRight" ? 1 : -1));
  }
});
const scrub = $("scrub");
function scrubAt(e) {
  const rect = scrub.getBoundingClientRect();
  jump(((e.clientX - rect.left) / rect.width) * duration());
}
scrub.onpointerdown = (e) => {
  dragging = true;
  scrub.setPointerCapture(e.pointerId);
  scrubAt(e);
};
scrub.onpointermove = (e) => {
  if (dragging) scrubAt(e);
};
scrub.onlostpointercapture = () => {
  dragging = false;
};
function meta({ duration, w, h }) {
  $("meta").textContent = [
    current.format,
    w + " × " + h,
    clock(duration),
    originals.includes(current) ? "Sample video" : "Local video",
  ].join("   ·   ");
  $("seek").max = duration;
  $("total").textContent = clock(duration);
  $("ruler").innerHTML = Array.from(
    { length: 7 },
    (_, i) => "<span>" + clock((i * duration) / 6, duration < 6) + "</span>",
  ).join("");
}
function timeline(data) {
  $("strip").replaceChildren();
  $("scenes").textContent =
    data.shots.length + (data.shots.length === 1 ? " scene" : " scenes");
  data.shots.forEach(({ t, length }, index) => {
    const scene = document.createElement("div");
    scene.dataset.index = index;
    scene.style.flexGrow = length;
    const count = Math.ceil((10 * length) / data.duration);
    for (let i = 0; i < count; i++) {
      const img = new Image();
      img.src = data.frames.findLast(
        (f) => f.t <= t + (i * length) / count + 0.001,
      ).img;
      img.alt = "";
      scene.append(img);
    }
    $("strip").append(scene);
  });
  update();
}
function tab(plan, ai = false) {
  $("insights").setAttribute("aria-pressed", !plan && !ai);
  $("plan").setAttribute("aria-pressed", plan);
  $("aiTab").setAttribute("aria-pressed", ai);
  $("points").hidden = plan || ai;
  $("experiment").hidden = !plan;
  $("ai").hidden = !ai;
  // The tab has its own button, so the shortcut below would repeat it.
  $("askAiButton").hidden = $("sends").hidden = ai;
}
$("plan").onclick = () => tab(true);
$("insights").onclick = () => tab(false);
$("aiTab").onclick = () => {
  tab(false, true);
  showAi();
};

// One AI review per clip, kept with the clip so switching back costs nothing.
function showAi() {
  const item = current;
  if (item.ai) {
    $("ai").innerHTML = renderReview(item.ai, clock);
  } else if (item.aiPending) {
    $("ai").innerHTML = '<p class="aiNote">Nova is watching the video…</p>';
  } else {
    $("ai").innerHTML =
      (item.aiError ? `<p class="aiError"></p>` : "") +
      '<p class="aiNote">Nova looks at 12 still frames and says what the ad shows, when the product appears and what to fix.</p>' +
      '<button class="primary" id="watch">Watch this video</button>';
    if (item.aiError) $("ai").querySelector(".aiError").textContent = item.aiError;
    $("watch").onclick = () => askAi();
  }
  for (const el of $("ai").querySelectorAll("[data-t]"))
    el.onclick = () => jump(+el.dataset.t);
}
async function askAi() {
  const item = current;
  tab(false, true);
  if (!item.ai && !item.aiPending) {
    item.aiPending = true;
    item.aiError = "";
    showAi();
    try {
      item.ai = await watchVideo(item.url, new AbortController().signal);
    } catch (error) {
      item.aiError = error.message;
    }
    item.aiPending = false;
  }
  if (current === item) showAi();
}
function show(data) {
  meta(data);
  timeline(data);
  $("progress").hidden = true;
  $("report").hidden = false;
  $("export").disabled = false;
  $("score").textContent = data.score;
  $("arc").style.strokeDasharray = data.score + " 100";
  $("bars").innerHTML = Object.entries(data.metrics)
    .map(
      ([name, n]) =>
        "<div><span>" +
        name +
        '</span><div class="meter"><b style="width:' +
        n +
        '%"></b></div><strong>' +
        n +
        "</strong></div>",
    )
    .join("");
  $("points").innerHTML = data.insights
    .map(
      ({ title, text, t, good }) =>
        '<button class="point ' +
        (good ? "good" : "tip") +
        '" data-t="' +
        t +
        '"><span class="dot"><i data-lucide="' +
        (good ? "check" : "lightbulb") +
        '"></i></span>' +
        '<span class="text"><strong>' +
        title +
        "</strong><span>" +
        text +
        '</span></span><span class="stamp"><i data-lucide="play" class="fill"></i>' +
        clock(t, true) +
        "</span></button>",
    )
    .join("");
  const test = data.experiment;
  $("experiment").innerHTML =
    "<h3>Test a single change</h3><p><b>A</b>Keep the current edit as your control.</p><p><b>B</b>" +
    test.edit +
    "</p><p>Split traffic evenly. Keep placement, audience and budget fixed. Compare <strong>" +
    test.metric.toLowerCase() +
    "</strong> and check that cost per order doesn’t rise.</p>" +
    (test.extend
      ? '<button class="primary" id="compare"><i data-lucide="panels-top-left"></i>Compare endings</button>'
      : '<button class="outline" data-t="' +
        test.t +
        '"><i data-lucide="play" class="fill"></i>Inspect at ' +
        clock(test.t, true) +
        "</button>");
  if (test.extend) $("compare").onclick = () => compareEndings(test.t);
  document.querySelectorAll("[data-t]").forEach(
    (el) =>
      (el.onclick = () => {
        jump(+el.dataset.t);
        if (innerWidth <= 900)
          $("player").scrollIntoView({ block: "center", behavior: "smooth" });
      }),
  );
  $("model").textContent =
    (data.usingVision
      ? "MobileNet V2 · Analyzed on this device"
      : "Motion-only review · Vision model unavailable") +
    (data.step > 0.3 ? " · Long video: quick cuts can be missed" : "");
  tab(false);
  draw();
}
function openModal(title, body) {
  $("modalTitle").textContent = title;
  $("body").innerHTML = body;
  video.pause();
  $("modal").showModal();
}
let previewFrame;
function compareEndings(start) {
  const hold = duration() - start;
  $("modal").classList.add("wide");
  openModal(
    "Compare endings",
    '<div class="comparison"><div><strong>A · Original · ' +
      Number(hold.toFixed(2)) +
      "s</strong><video muted playsinline></video></div>" +
      "<div><strong>B · Extended · 2s</strong><video muted playsinline></video></div></div>" +
      "<p>Both cuts start together. B freezes the last frame to give the closing shot two full seconds.</p>" +
      '<button class="primary" id="again">Replay comparison</button>',
  );
  const clips = Array.from($("body").querySelectorAll("video"));
  function replay() {
    cancelAnimationFrame(previewFrame);
    for (const v of clips) {
      v.style.opacity = 1;
      v.currentTime = Math.max(0, start - 1);
      v.play().catch(() => {});
    }
    let finish;
    function tick(now) {
      if (clips[0].ended) {
        finish ??= now;
        clips[0].style.opacity = 0;
        if (now - finish >= (2 - hold) * 1000) {
          // Return to both final frames after the timing comparison.
          clips[0].style.opacity = 1;
          return;
        }
      }
      previewFrame = requestAnimationFrame(tick);
    }
    previewFrame = requestAnimationFrame(tick);
  }
  for (const v of clips) {
    v.src = current.url;
    v.muted = true;
  }
  $("again").onclick = replay;
  replay();
}
$("watchFilm").onclick = () => {
  $("modal").classList.add("wide", "film");
  openModal(
    "See how it works",
    '<video controls autoplay playsinline poster="./film-poster.jpg" src="./api/film"></video>',
  );
};
$("modal").onclose = () => {
  cancelAnimationFrame(previewFrame);
  $("modal").classList.remove("wide", "film");
  // Stop the sound and the download before the player is removed.
  for (const v of $("body").querySelectorAll("video")) {
    v.pause();
    v.removeAttribute("src");
    v.load();
  }
  $("body").replaceChildren();
};
$("close").onclick = () => $("modal").close();
$("modal").onclick = (e) => {
  if (e.target === $("modal")) $("modal").close();
};
$("about").onclick = () =>
  openModal(
    "How AdPilot reviews a video",
    "<p>Upload or drop a browser-playable video. AdPilot samples two to four frames a second on your device. A MobileNet V2 vision model compares visual features to spot scene changes alongside pixel differences.</p>" +
      "<p>The score combines opening movement and brightness (40%), contrast (30%) and pacing (30%). These are editing cues, not sales forecasts. Audio, words and marketing claims aren’t evaluated.</p>" +
      "<p>Click an insight to seek to its frame. Drag the timeline to scrub, use Space to play and the arrow keys to step one second. Switch to A/B test plan for a proposed experiment.</p>",
  );
$("help").onclick = () =>
  openModal(
    "What is AdPilot?",
    "<p>Marketing teams run several versions of an ad, then have to decide which one gets the rest of the money. The cheapest one is not always allowed: it may bring too many returns, or break a rule about what the video shows.</p>" +
      "<p><b>Agent</b> reads the sales reports and the client’s rules, watches each video and splits the budget. It says why it refused each ad and keeps back money it cannot justify.</p>" +
      "<p><b>Video review</b> scores any clip you upload, on your own device. Press <b>Have the AI watch this video</b> and Nova reviews 12 still frames of it. <b>Library</b> holds the clips.</p>" +
      "<p>Amazon Nova 2 Lite reads and watches. Python does the arithmetic and makes the decision.</p>",
  );
$("rename").onclick = () => {
  openModal(
    "Rename video",
    '<form><input aria-label="Video title" required maxlength="80"><button class="primary">Save</button></form>',
  );
  const input = $("body").querySelector("input");
  input.value = current.name;
  input.select();
  input.form.onsubmit = (e) => {
    e.preventDefault();
    if (input.value.trim())
      current.name = $("name").textContent = input.value.trim();
    $("modal").close();
  };
};
$("export").onclick = () => {
  if (!current.data) return;
  const { score, metrics, insights, experiment, usingVision } = current.data;
  const text = [
    "AdPilot / " + current.name,
    $("meta").textContent,
    usingVision ? "MobileNet V2 + motion" : "Motion only",
    "Visual score: " + score + "/100",
    ...Object.entries(metrics).map(([key, value]) => key + ": " + value),
    "",
    ...insights.map(
      (x) => clock(x.t, true) + "   " + x.title + "\n" + x.text + "\n",
    ),
    "A/B test plan",
    "A: Keep the current edit.",
    "B: " + experiment.edit,
    "Compare " +
      experiment.metric.toLowerCase() +
      " at equal spend and audience, holding placement fixed. Check cost per order.",
    "",
    "Frame-based editing suggestions only. No performance data measured.",
  ].join("\n");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(
    new Blob([text], { type: "text/plain;charset=utf-8" }),
  );
  link.download = "AdPilot - " + current.name + ".txt";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 2000);
};
function navigate(shelf, agent = false) {
  stopBatch();
  $("agent").hidden = !agent;
  $("agentTab").setAttribute("aria-current", agent ? "page" : "false");
  $("desk").hidden = shelf || agent;
  $("shelf").hidden = !shelf;
  $("studio").setAttribute(
    "aria-current",
    shelf || agent ? "false" : "page",
  );
  if (agent) video.pause();
  window.scrollTo(0, 0);
  $("library").setAttribute("aria-current", shelf ? "page" : "false");
  if (shelf) {
    video.pause();
    cards();
  }
}
let batchController;
function stopBatch() {
  batchController?.abort();
  batchController = null;
  for (const preview of $("cards").querySelectorAll("video")) preview.pause();
  $("playAll").textContent = "Play all";
  $("reviewAll").disabled = false;
  $("reviewAll").textContent = "Analyze all";
  $("batchStatus").textContent = "";
}
function details(item, el) {
  const data = item.data;
  el.querySelector("span").textContent = data
    ? clock(data.duration, true) +
      " · " +
      data.shots.length +
      (data.shots.length === 1 ? " shot · " : " shots · ") +
      (data.usingVision ? "MobileNet V2" : "Motion only")
    : "Open video";
  el.querySelector("em").textContent = data
    ? data.experiment.title + "   ↗"
    : "";
}
function cards() {
  $("cards").replaceChildren();
  for (const item of library) {
    const el = document.createElement("button");
    el.innerHTML =
      '<video muted loop playsinline preload="none"></video><strong></strong><span></span><em></em>';
    const preview = el.querySelector("video");
    preview.poster = item.poster || item.data?.frames[0].img || "./mark.svg";
    preview.muted = true;
    preview.src = item.url;
    el.querySelector("strong").textContent = item.name;
    details(item, el);
    el.onclick = () => select(item);
    $("cards").append(el);
  }
}
$("playAll").onclick = async () => {
  const list = [...$("cards").querySelectorAll("video")];
  if (list.some((v) => !v.paused)) {
    list.forEach((v) => v.pause());
    $("playAll").textContent = "Play all";
    return;
  }
  $("playAll").textContent = "Pause all";
  const plays = await Promise.allSettled(list.map((v) => v.play()));
  if (!$("shelf").hidden && plays.some((p) => p.status === "rejected")) {
    $("batchStatus").textContent =
      "Some videos couldn’t play. Open a clip to check its format.";
    if (list.every((v) => v.paused)) $("playAll").textContent = "Play all";
  }
};
$("reviewAll").onclick = async () => {
  batchController = new AbortController();
  const { signal } = batchController;
  $("reviewAll").disabled = true;
  $("reviewAll").textContent = "Analyzing…";
  try {
    for (const [idx, item] of library.entries()) {
      if (!item.data) {
        const result = await analyze(item.url, signal, (p) => {
          if (signal.aborted) return;
          $("batchStatus").textContent =
            "Reviewing " +
            (idx + 1) +
            " of " +
            library.length +
            " · " +
            item.name +
            " · " +
            p.progress +
            "%";
        });
        if (signal.aborted) return;
        item.data = result;
      }
      details(item, $("cards").children[idx]);
    }
    $("batchStatus").textContent =
      library.length +
      " clips reviewed on this device. Each suggestion comes from the selected video’s own frames.";
  } catch (error) {
    if (!signal.aborted)
      $("batchStatus").textContent = "Review stopped. " + error.message;
  } finally {
    if (!signal.aborted) {
      $("reviewAll").disabled = false;
      $("reviewAll").textContent = "Analyze all";
      batchController = null;
    }
  }
};
$("library").onclick = () => navigate(true);
$("studio").onclick = () => navigate(false);
async function select(item) {
  navigate(false);
  controller?.abort();
  controller = new AbortController();
  const { signal } = controller;
  current = item;
  video.pause();
  video.poster = item.poster || "";
  video.src = item.url;
  $("speed").textContent = "1×";
  $("name").textContent = item.name;
  $("export").disabled = true;
  $("report").hidden = true;
  $("ai").innerHTML = "";
  $("progress").hidden = false;
  $("progress").querySelector("span").textContent = "Reading video";
  $("progress").querySelector("progress").value = 0;
  $("strip").replaceChildren();
  for (const id of ["ruler", "meta", "scenes", "total"]) $(id).textContent = "";
  update();
  if (item.data) {
    show(item.data);
    return;
  }
  try {
    item.data = await analyze(item.url, signal, (p) => {
      if (signal.aborted) return;
      if (p.duration) meta(p);
      $("progress").querySelector("span").textContent =
        p.stage + " · " + p.progress + "%";
      $("progress").querySelector("progress").value = p.progress;
      if (p.frame && $("strip").childElementCount < 11) {
        const img = new Image();
        img.alt = "";
        img.src = p.frame.img;
        $("strip").append(img);
      }
    });
    if (!signal.aborted) {
      show(item.data);
      if (!$("shelf").hidden)
        details(item, $("cards").children[library.indexOf(item)]);
    }
  } catch (error) {
    if (signal.aborted) return;
    if (!originals.includes(item)) {
      library.splice(library.indexOf(item), 1);
      URL.revokeObjectURL(item.url);
      select(sample);
    } else {
      $("progress").querySelector("span").textContent =
        "Review failed. Upload another clip to retry.";
    }
    openModal("Couldn’t review the video", "<p></p>");
    $("body").firstChild.textContent = error.message;
  }
}
function upload(file) {
  if (!file) return;
  const item = {
    name: file.name.replace(/\.[^.]+$/, "") || "Untitled",
    url: URL.createObjectURL(file),
    format: file.name.split(".").pop().slice(0, 8).toUpperCase(),
  };
  library.push(item);
  select(item);
}
document.querySelector(".upload").onclick = () => $("file").click();
$("file").onchange = (e) => {
  upload(e.target.files[0]);
  e.target.value = "";
};
window.ondragover = (e) => {
  if (e.dataTransfer.types.includes("Files")) {
    e.preventDefault();
    $("drop").hidden = false;
  }
};
window.ondragleave = (e) => {
  if (!e.relatedTarget) $("drop").hidden = true;
};
window.ondrop = (e) => {
  e.preventDefault();
  $("drop").hidden = true;
  upload(e.dataTransfer.files[0]);
};
const connectAgent = campaignAgent({
  openModal,
  draw,
  // Open one of the agent's creatives in the studio for a frame-level review.
  inspect: (ad) => {
    let item = library.find((x) => x.url === ad.url);
    if (!item) library.push((item = ad));
    select(item);
  },
});
$("agentTab").onclick = $("home").onclick = () => navigate(false, true);
$("askAiButton").onclick = () => {
  askAi();
  $("ai").scrollIntoView({ block: "nearest", behavior: "smooth" });
};
draw();
select(sample);
navigate(false, true);
connectAgent().then(draw);
