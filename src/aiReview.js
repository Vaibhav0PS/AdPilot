// "Have the AI watch this video": sample a few frames here, let Nova look at them.
import { ready } from "./analyze.js";

const esc = (x) =>
  String(x ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );

// Three frames in the opening second, then nine spread across the rest.
export function sampleTimes(duration) {
  const opening = [0.1, 0.5, 0.95];
  const end = duration - 0.15;
  const rest = Array.from({ length: 9 }, (_, i) => 1.5 + ((end - 1.5) * i) / 8);
  const all = duration > 3 ? [...opening, ...rest] : Array.from({ length: 6 }, (_, i) => (duration * (i + 0.5)) / 6);
  return all.filter((t, i) => t >= 0 && t <= duration && (!i || t > all[i - 1]));
}

async function grab(url, signal) {
  const video = document.createElement("video");
  video.muted = video.playsInline = true;
  video.preload = "auto";
  const canvas = document.createElement("canvas");
  try {
    video.src = url;
    await ready(video, "loadeddata", signal);
    const { duration, videoWidth: w, videoHeight: h } = video;
    const scale = Math.min(1, 512 / Math.max(w, h));
    canvas.width = Math.round(w * scale);
    canvas.height = Math.round(h * scale);
    const frames = [];
    for (const t of sampleTimes(duration)) {
      const next = ready(video, "seeked", signal);
      video.currentTime = t;
      await next;
      canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
      frames.push({ t, image: canvas.toDataURL("image/jpeg", 0.68).split(",")[1] });
    }
    return { duration, frames };
  } finally {
    video.removeAttribute("src");
    video.load();
  }
}

export async function watchVideo(url, signal) {
  const payload = await grab(url, signal);
  const response = await fetch("./api/review-video", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    signal,
    body: JSON.stringify(payload),
  }).catch(() => {
    throw new Error("The agent server is not reachable.");
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error || "The review failed. Try again.");
  return body;
}

export function renderReview(r, clock) {
  const stamp = (t) => `<button class="stamp" data-t="${t}">▶ ${clock(t, true)}</button>`;
  const first =
    r.product_first_s == null
      ? "The product is not clearly visible in any sampled frame."
      : r.product_first_s <= 1
        ? "The product is visible in the first second."
        : `The product is first seen at ${r.product_first_s.toFixed(1)}s. Many clients require it in the first second.`;
  const ok = r.product_first_s != null && r.product_first_s <= 1;
  return `<p class="aiSummary"><b>${esc(r.product)}</b>. ${esc(r.summary)}</p>
    <ul class="aiChecks">
      <li class="${ok ? "good" : "tip"}">${esc(first)} ${r.product_first_s == null ? "" : stamp(r.product_first_s)}</li>
      <li class="${r.cta ? "good" : "tip"}">${r.cta ? `Call to action: “${esc(r.cta)}” ${r.cta_s == null ? "" : stamp(r.cta_s)}` : "No call to action seen on screen."}</li>
      ${r.good.map((g) => `<li class="good">${esc(g)}</li>`).join("")}
    </ul>
    ${r.fixes.length ? `<h3>Fix before spending</h3><ul class="aiChecks">${r.fixes.map((f) => `<li class="tip"><b>${esc(f.problem)}</b> ${esc(f.fix)} ${stamp(f.t)}</li>`).join("")}</ul>` : ""}
    <h3>Then test</h3><p>${esc(r.test)}</p>
    <p class="aiMoney">${r.is_ad ? "This video has no sales results yet, so AdPilot would give it test money only, never rollout money." : "This does not look like an advertisement, so AdPilot would not fund it."}</p>
    <p class="aiNote">Amazon Nova looked at ${r.frames} still frames. It cannot hear the audio, and quick moments between frames can be missed.</p>`;
}
