import { useRef, useLayoutEffect } from "react";
import {
  AbsoluteFill,
  staticFile,
  useCurrentFrame,
  useDelayRender,
  useVideoConfig,
} from "remotion";
import { Audio } from "@remotion/media";
import { paint, sources } from "./paint";

const cache = new Map<string, Promise<HTMLImageElement>>();
function load(file: string) {
  let promise = cache.get(file);
  if (!promise) {
    const image = new Image();
    image.src = staticFile("film/" + file);
    promise = image.decode().then(() => image);
    cache.set(file, promise);
    if (cache.size > 46) cache.delete(cache.keys().next().value as string);
  }
  return promise;
}

export function Iceberg() {
  const { width, height, fps } = useVideoConfig();
  const canvas = useRef<HTMLCanvasElement>(null);
  const time = useCurrentFrame() / fps;
  const { delayRender, continueRender, cancelRender } = useDelayRender();
  useLayoutEffect(() => {
    let live = true;
    const handle = delayRender("Decoding AdPilot footage");
    Promise.all(
      Object.entries(sources(time)).map(
        async ([key, file]) => [key, await load(file)] as const,
      ),
    )
      .then((pairs) => {
        if (!live) return;
        const ctx = canvas.current?.getContext("2d");
        if (!ctx) throw new Error("No 2D rendering context");
        ctx.setTransform(width / 1920, 0, 0, height / 1080, 0, 0);
        paint(ctx, time, Object.fromEntries(pairs));
        continueRender(handle);
        live = false;
      })
      .catch((reason) => {
        if (live) cancelRender(reason);
      });
    return () => {
      if (live) continueRender(handle);
      live = false;
    };
  }, [time, width, height, delayRender, continueRender, cancelRender]);
  return (
    <AbsoluteFill style={{ background: "#080f14" }}>
      <canvas width={width} height={height} ref={canvas} />
      <Audio src={staticFile("film/iceberg.mp3")} />
    </AbsoluteFill>
  );
}
