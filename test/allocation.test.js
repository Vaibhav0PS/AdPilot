import { test } from "node:test";
import assert from "node:assert/strict";
import { allocate, brief, reports } from "../src/allocate.js";
const run = (change = {}, rows = reports) =>
  allocate({ ...brief, ...change }, rows, "Two-second ending");
test("excludes future evidence and blocks the click leader", () => {
  const p = run();
  assert.deepEqual(
    p.channels.map((c) => [c.name, c.cpo, c.amount]),
    [
      ["Shorts", 120, 45000],
      ["Stories", 150, 30000],
      ["Reels", 100, 0],
    ],
  );
  assert.equal(p.channels[2].blocked, "Over limit");
  assert.equal(p.audit[3].reason, "After cutoff");
  assert.deepEqual(
    [p.media, p.experiment.reserved, p.held],
    [75000, 22000, 3000],
  );
});
test("limits include equality and a new top channel displaces the previous plan", () => {
  const p = run({ ceiling: 10 });
  assert.deepEqual(
    p.channels.map((c) => [c.name, c.amount]),
    [
      ["Reels", 60000],
      ["Shorts", 40000],
      ["Stories", 0],
    ],
  );
});
test("only completed in-scope reports are pooled by orders", () => {
  const p = run({ cutoff: 20 }, [
    ...reports,
    ...[
      { market: "FR" },
      { audience: "Other" },
      { complete: false },
      { channel: "Other" },
      { returns: 999 },
    ].map((x) => ({ ...reports[0], ...x })),
  ]);
  assert.equal(p.channels[0].name, "Stories");
  assert.equal(p.channels[0].cpo, 100);
  assert.equal(p.channels[0].rate, 2.5);
  assert.equal(p.audit.filter((r) => r.reason === "Included").length, 4);
  assert.equal(p.experiment.reason, "Results too late");
  assert.equal(run({ cutoff: 19 }).experiment.reserved, 22000);
});
test("an experiment needs an edit, both arms and the fee", () => {
  assert.equal(allocate(brief).held, 25000);
  assert.equal(run({ budget: 85000 }).held, 10000);
  assert.equal(run({ budget: 96999 }).experiment.reserved, 0);
  assert.equal(run({ budget: 97000 }).experiment.reserved, 22000);
  assert.equal(run({}, []).held, 100000);
  assert.throws(() => run({ budget: -1 }), RangeError);
});
test("all slider states conserve the entire budget", () => {
  for (let budget = 50000; budget <= 150000; budget += 5000)
    for (let ceiling = 3; ceiling <= 12; ceiling++)
      for (let cutoff = 16; cutoff <= 22; cutoff++) {
        const p = run({ budget, ceiling, cutoff });
        assert.equal(
          p.channels.reduce((a, c) => a + c.amount, 0) +
            p.experiment.reserved +
            p.held,
          budget,
        );
        assert.ok(
          p.held >= 0 &&
            p.channels.every(
              (c) => c.amount <= c.cap && (!c.blocked || !c.amount),
            ),
        );
      }
});
