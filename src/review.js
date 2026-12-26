// Inputs are ordered samples with RGB thumbnails and optional MobileNet vectors.
const clamp = (n) => Math.max(0, Math.min(100, Math.round(n)));
const mean = (a) => a.reduce((sum, x) => sum + x, 0) / Math.max(1, a.length);

export function cosineDistance(a, b) {
  let dot = 0,
    aa = 0,
    bb = 0;
  for (let i = 0; i < a.length; i++) {
    dot += a[i] * b[i];
    aa += a[i] * a[i];
    bb += b[i] * b[i];
  }
  return 1 - dot / (Math.sqrt(aa * bb) || 1);
}

export function inspect(rgba, previous) {
  let sum = 0,
    squares = 0,
    change = 0;
  const pixels = rgba.length / 4;
  for (let i = 0; i < rgba.length; i += 4) {
    const luma = 0.2126 * rgba[i] + 0.7152 * rgba[i + 1] + 0.0722 * rgba[i + 2];
    sum += luma;
    squares += luma * luma;
    if (previous) {
      for (let j = i; j < i + 3; j++) change += Math.abs(rgba[j] - previous[j]);
    }
  }
  return {
    light: sum / pixels,
    contrast: Math.sqrt(Math.max(0, squares / pixels - (sum / pixels) ** 2)),
    change: change / (pixels * 765),
  };
}

export function review(frames, duration) {
  const cuts = [frames[0]];
  const limit = Math.min(3, duration * 0.35);
  const opening = frames.filter((f) => f.t < limit);
  const contrast = mean(frames.map((f) => f.contrast));
  const motion = mean(opening.slice(1).map((f) => f.change));
  const usingVision = frames.every((f) => f.vector);
  for (let i = 1; i < frames.length; i++) {
    const f = frames[i];
    const distance = usingVision
      ? cosineDistance(frames[i - 1].vector, f.vector)
      : 0;
    // A short motion spike can reveal a cut between two shots of the same subject.
    const spike =
      f.change > 0.1 &&
      f.change > 1.2 * frames[i - 1].change &&
      frames[i + 1]?.change < 0.6 * f.change &&
      frames[i - 1].t > 0;
    if (
      (spike || f.change > 0.21 || (distance > 0.33 && f.change > 0.075)) &&
      f.t - cuts.at(-1).t >= 0.65 &&
      duration - f.t >= 0.25
    )
      cuts.push(f);
  }
  const shots = cuts.map((f, i) => ({
    ...f,
    length: (cuts[i + 1]?.t ?? duration) - f.t,
  }));
  const longest = shots.reduce((a, b) => (b.length > a.length ? b : a));
  const last = shots.at(-1);
  const dark = mean(opening.map((f) => f.light)) < 36;
  const slow = motion < 0.022;
  const busy = last.length < 1.5;
  const still =
    mean(frames.filter((f) => f.t >= duration - 1.5).map((f) => f.change)) <
    0.05;
  const gap = longest.length > Math.max(4, duration * 0.65);
  const openingScore = clamp(Math.min(95, 35 + motion * 930) - (dark ? 36 : 0));
  const clarity = clamp(contrast * 1.65);
  const pacing = clamp(
    96 -
      (gap ? 32 : 0) -
      (busy ? 25 : 0) -
      (still ? 0 : 14) -
      Math.max(0, shots.length / duration - 0.6) * 60,
  );
  const score = clamp(0.4 * openingScore + 0.3 * clarity + 0.3 * pacing);
  const insights = [
    {
      t: 0,
      good: !dark && !slow,
      title: dark
        ? "Brighten the opening"
        : slow
          ? "Start with movement"
          : "Strong opening hook",
      text: dark
        ? "The first frames are dark. Try opening on a well-lit view of the product."
        : slow
          ? "There’s little change at the start. Test a tighter cut that gets to the action sooner."
          : "Movement starts in the first " +
            Number(limit.toFixed(1)) +
            " seconds. Keep that motion ahead of any title card.",
    },
    {
      t: gap
        ? longest.t
        : (shots[1]?.t ?? frames[Math.floor(frames.length / 2)].t),
      good: !gap && contrast >= 36,
      title: gap
        ? "Break up the long take"
        : contrast < 36
          ? "Increase visual contrast"
          : "Clear visual rhythm",
      text: gap
        ? "One shot holds for " +
          longest.length.toFixed(1) +
          "s. Try cutting to a detail halfway through it."
        : contrast < 36
          ? "The tonal range is narrow. Try a stronger light or a contrasting backdrop."
          : shots.length > 1
            ? "The opening shot lasts " +
              Number(shots[0].length.toFixed(2)) +
              "s. Use the first cut to bring a product detail into focus."
            : "The frame has clear light and dark separation. Keep the subject against this background.",
    },
    {
      t: last.t || Math.max(0, duration - 1.5),
      good: !busy && still,
      title: busy || !still ? "Give the ending room" : "A steady finish",
      text: busy
        ? "The last shot lasts just " +
          Number(last.length.toFixed(2)) +
          "s. Test a two-second hold so viewers can read the call to action."
        : !still
          ? "There’s movement right up to the end. Test a steady closing frame for the call to action."
          : "The final frames stay relatively still. This is a good place for a short call to action.",
    },
  ];
  const focus = insights.find((x) => !x.good) || insights[0];
  return {
    score,
    insights,
    shots: shots.map(({ t, length }) => ({ t, length })),
    usingVision,
    metrics: { Opening: openingScore, Contrast: clarity, Pacing: pacing },
    experiment: {
      t: focus.t,
      title: focus.title,
      extend: focus === insights[2] && busy,
      edit: focus.good
        ? "Try a close-up in the first second. Keep the rest of the sequence intact."
        : focus.text,
      metric:
        focus === insights[0]
          ? "Three-second view rate"
          : "Video completion rate",
    },
  };
}
