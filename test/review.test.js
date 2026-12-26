import { test } from "node:test";
import assert from "node:assert/strict";
import { inspect, review, cosineDistance } from "../src/review.js";

test("black frame has zero contrast and motion", () => {
  assert.deepEqual(inspect([0, 0, 0, 255]), {
    light: 0,
    contrast: 0,
    change: 0,
  });
});
test("embeddings distinguish hard changes from a lighting shift", () => {
  assert.equal(cosineDistance([1, 0], [2, 0]), 0);
  const frames = [
    [1, 0],
    [2, 0],
    [0, 1],
  ].map((vector, t) => ({ t, vector, light: 100, change: 0.1, contrast: 50 }));
  const result = review(frames, 3);
  assert.deepEqual(result.shots, [
    { t: 0, length: 2 },
    { t: 2, length: 1 },
  ]);
  assert.equal(result.usingVision, true);
  assert.equal(result.experiment.t, 2);
});
test("static dark clips have a weak opening and no invented cuts", () => {
  const r = review([{ t: 0, light: 0, change: 0, contrast: 0 }], 1);
  assert.equal(r.metrics.Opening, 0);
  assert.equal(r.usingVision, false);
  assert.equal(r.shots.length, 1);
  assert.equal(r.insights[0].good, false);
});
test("a short change between similar subjects can be a cut", () => {
  const frames = [0, 0.04, 0.16, 0.04, 0.03, 0.15, 0.15, 0.14].map(
    (change, i) => ({
      t: i / 2,
      change,
      light: 90,
      contrast: 50,
      vector: [1, 1],
    }),
  );
  assert.deepEqual(
    review(frames, 4).shots.map((s) => s.t),
    [0, 1],
  );
});
test("suggest a longer hold when only the ending needs work", () => {
  const frames = [0, 0.06, 0.06, 0.32, 0.01].map((change, t) => ({
    t,
    change,
    light: 90,
    contrast: 50,
  }));
  assert.equal(review(frames, 4.25).experiment.extend, true);
});
