import { inspect, review } from "./review.js";

let pendingModel;
async function loadVision() {
  const [tf, mobile] = await Promise.all([
    import("@tensorflow/tfjs"),
    import("@tensorflow-models/mobilenet"),
  ]);
  await tf.ready();
  return mobile.load({
    version: 2,
    alpha: 0.5,
    modelUrl: import.meta.env.BASE_URL + "model/model.json",
    inputRange: [0, 1],
  });
}

export function ready(video, event, signal) {
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => fail(), 10000);
    function finish() {
      clearTimeout(timeout);
      video.removeEventListener(event, ok);
      video.removeEventListener("error", fail);
      signal.removeEventListener("abort", fail);
    }
    function ok() {
      finish();
      resolve();
    }
    function fail() {
      finish();
      reject(
        new Error(
          "Unable to decode this clip. Try an H.264 MP4 or a WebM video.",
        ),
      );
    }
    video.addEventListener(event, ok);
    video.addEventListener("error", fail);
    signal.addEventListener("abort", fail);
  });
}

export async function analyze(url, signal, onProgress) {
  const video = document.createElement("video");
  video.muted = video.playsInline = true;
  video.preload = "auto";
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  const frames = [];
  let previous;
  try {
    video.src = url;
    await ready(video, "loadeddata", signal);
    const { duration, videoWidth: w, videoHeight: h } = video;
    if (!w || !h || !Number.isFinite(duration) || duration <= 0)
      throw new Error("This file has no playable video track or duration.");
    // Four frames a second for short spots, two for longer videos. Wider gaps
    // make every sample look like a new scene.
    const count = Math.min(240, Math.max(12, Math.ceil(duration * (duration <= 15 ? 4 : 2))));
    canvas.width = Math.round(224 * Math.min(1, w / h)) || 1;
    canvas.height = Math.round(224 * Math.min(1, h / w)) || 1;
    onProgress({ duration, w, h, stage: "Loading vision model", progress: 2 });
    pendingModel ??= loadVision().catch((e) => {
      console.warn("Motion-only review", e);
      pendingModel = null;
      return null;
    });
    let model = await pendingModel;
    for (let i = 0; i < count; i++) {
      signal.throwIfAborted();
      const t = (i * duration) / count;
      if (i) {
        const next = ready(video, "seeked", signal);
        video.currentTime = t;
        await next;
      }
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      const pixels = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
      const frame = { t, ...inspect(pixels, previous) };
      previous = pixels;
      if (model) {
        let tensor;
        try {
          tensor = model.infer(canvas, true);
          frame.vector = await tensor.data();
        } catch (e) {
          console.warn("Embedding failed. Using pixel changes.", e);
          model = null;
        } finally {
          tensor?.dispose();
        }
      }
      frame.img = canvas.toDataURL("image/jpeg", 0.82);
      frames.push(frame);
      onProgress({
        stage: model ? "Comparing frames" : "Measuring motion",
        progress: Math.round(5 + (94 * (i + 1)) / count),
        frame,
      });
      if (i % 4 === 0) await new Promise((r) => setTimeout(r, 0));
    }
    const result = review(frames, duration);
    return {
      ...result,
      step: duration / count,
      duration,
      w,
      h,
      frames: frames.map(({ t, img }) => ({ t, img })),
    };
  } finally {
    video.removeAttribute("src");
    video.load();
  }
}
