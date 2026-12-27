// Both the native export and the Studio composition execute paint.ts.
const { createCanvas, loadImage } = require("@napi-rs/canvas");
const fs = require("node:fs");
const path = require("node:path");
const { once } = require("node:events");
const { spawn } = require("node:child_process");
const { buildSync } = require("esbuild");
const root = path.resolve(__dirname, "..");
process.chdir(root);
const js = buildSync({
  entryPoints: ["src/film/paint.ts"],
  bundle: true,
  write: false,
  platform: "node",
  format: "cjs",
}).outputFiles[0].text;
const mod = { exports: {} };
new Function("module", "exports", js)(mod, mod.exports);
const { paint, sources, frames } = mod.exports;
const [mode, ...args] = process.argv.slice(2);
const scale = mode === "proof" ? 0.5 : mode === "sheet" ? 0.25 : 1.5;
const w = 1920 * scale,
  h = 1080 * scale;
const canvas = createCanvas(w, h);
const c = canvas.getContext("2d");
c.scale(scale, scale);
const assets = new Map();
async function frame(t) {
  const refs = sources(t);
  const imgs = {};
  await Promise.all(
    Object.entries(refs).map(async ([key, file]) => {
      if (!assets.has(file))
        assets.set(
          file,
          loadImage(fs.readFileSync(path.resolve("public/film", file))),
        );
      imgs[key] = await assets.get(file);
    }),
  );
  if (assets.size > 40) {
    const keep = new Set(Object.values(refs));
    for (const file of assets.keys()) if (!keep.has(file)) assets.delete(file);
  }
  c.save();
  paint(c, t, imgs);
  c.restore();
}
async function run() {
  if (mode === "preflight") {
    const files = new Set();
    for (let i = 0; i < frames; i++)
      for (const file of Object.values(sources(i / 60))) files.add(file);
    for (const file of files) fs.accessSync(path.resolve("public/film", file));
    console.log(files.size, "sources ready for", frames, "frames");
  } else if (mode === "part") {
    const [exe, fname, first, last] = args;
    const job = spawn(
      exe,
      [
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pixel_format",
        "rgba",
        "-s",
        w + "x" + h,
        "-r",
        "60",
        "-i",
        "pipe:0",
        "-an",
        "-filter_threads",
        "2",
        "-vf",
        "scale=in_range=full:out_range=tv:out_color_matrix=bt709,format=yuv420p",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-c:v",
        "libx264",
        "-threads",
        "5",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-maxrate",
        "4950k",
        "-bufsize",
        "6250k",
        "-video_track_timescale",
        "60000",
        fname,
      ],
      { stdio: ["pipe", "ignore", "inherit"] },
    );
    const exit = once(job, "close");
    const start = Date.now();
    for (let i = Number(first); i < Number(last); i++) {
      await frame(i / 60);
      // Do not draw over memory still in the stdin buffer.
      await new Promise((res, rej) =>
        job.stdin.write(canvas.data(), (err) => (err ? rej(err) : res())),
      );
      if ((i - first) % 60 === 59)
        console.log(
          i,
          ((1000 * (i - first + 1)) / (Date.now() - start)).toFixed(1) + "fps",
          Math.round(process.memoryUsage().rss / 1e6) + "MB",
        );
    }
    job.stdin.end();
    if ((await exit)[0] !== 0) throw new Error("encode failed");
  } else {
    const name =
      mode === "proof" || mode === "sheet" ? "out/proof" : "film/preview";
    fs.mkdirSync(name, { recursive: true });
    for (const a of args) {
      const i = Math.round(+a * 60);
      if (i < 0 || i >= frames) throw new Error("Out of range");
      await frame(i / 60);
      fs.writeFileSync(
        name + "/" + a + ".jpg",
        canvas.toBuffer("image/jpeg", 94),
      );
    }
  }
}
run().catch((e) => {
  console.error(e);
  process.exit(1);
});
