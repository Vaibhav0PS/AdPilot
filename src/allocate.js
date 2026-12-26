// Fictional, independent delivery reports. Amounts are whole INR.
// All dates in this scenario are days in December 2026, end of day IST.
export const reports = [
  {
    id: "IN-41",
    day: 14,
    channel: "Shorts",
    spend: 24000,
    clicks: 3800,
    orders: 200,
    returns: 8,
  },
  {
    id: "IN-42",
    day: 16,
    channel: "Stories",
    spend: 27000,
    clicks: 3100,
    orders: 180,
    returns: 9,
  },
  {
    id: "IN-43",
    day: 18,
    channel: "Reels",
    spend: 18000,
    clicks: 6200,
    orders: 180,
    returns: 18,
  },
  {
    id: "IN-44",
    day: 20,
    channel: "Stories",
    spend: 9000,
    clicks: 2200,
    orders: 180,
    returns: 0,
  },
].map((row) => ({
  ...row,
  market: "IN",
  audience: "Prospecting",
  complete: true,
}));

export const brief = {
  budget: 100000,
  ceiling: 8,
  cutoff: 18,
  deadline: 25,
  market: "IN",
  audience: "Prospecting",
  caps: { Shorts: 45000, Stories: 30000, Reels: 60000 },
  trial: { perArm: 10000, fee: 2000, liveDays: 4, reportingDays: 2 },
};

export function allocate(request, records = reports, edit = null) {
  const { budget, ceiling, cutoff, deadline, market, audience, caps, trial } =
    request;
  const whole = (x) => Number.isSafeInteger(x) && x >= 0;
  if (
    ![
      budget,
      cutoff,
      deadline,
      ...Object.values(caps),
      ...Object.values(trial),
    ].every(whole) ||
    !Number.isFinite(ceiling) ||
    ceiling < 0 ||
    ceiling > 100
  )
    throw new RangeError("Invalid campaign constraints");
  const audit = records.map((r) => {
    let reason = "Included";
    if (r.day > cutoff) reason = "After cutoff";
    else if (!r.complete) reason = "Incomplete";
    else if (
      r.market !== market ||
      r.audience !== audience ||
      !Object.hasOwn(caps, r.channel)
    )
      reason = "Outside brief";
    else if (
      ![r.spend, r.clicks, r.orders, r.returns, r.day].every(whole) ||
      r.returns > r.orders
    )
      reason = "Invalid report";
    return { ...r, reason };
  });
  const channels = Object.entries(caps).map(([name, cap]) => {
    const rows = audit.filter(
      (r) => r.channel === name && r.reason === "Included",
    );
    const total = (key) => rows.reduce((sum, r) => sum + r[key], 0);
    const orders = total("orders"),
      returned = total("returns");
    const cpo = orders ? total("spend") / orders : null;
    const rate = orders ? (100 * returned) / orders : null;
    const blocked = !orders
      ? "No orders"
      : 100 * returned > ceiling * orders
        ? "Over limit"
        : null;
    return {
      name,
      cap,
      cpo,
      rate,
      blocked,
      orders,
      clicks: total("clicks"),
      reports: rows.map((r) => r.id),
      amount: 0,
    };
  });
  // Primary objective: prefer lower historical cost per order within each cap.
  channels.sort(
    (a, b) =>
      Number(!!a.blocked) - Number(!!b.blocked) ||
      (a.cpo ?? Infinity) - (b.cpo ?? Infinity) ||
      a.name.localeCompare(b.name),
  );
  let balance = budget;
  for (const row of channels) {
    if (row.blocked) continue;
    row.amount = Math.min(row.cap, balance);
    balance -= row.amount;
  }
  // The independent A/B placement is a single package, never a partial purchase.
  const cost = 2 * trial.perArm + trial.fee;
  const ready = cutoff + trial.liveDays + trial.reportingDays;
  const reason = !edit
    ? "Review pending"
    : !channels.some((r) => !r.blocked)
      ? "No eligible channel"
      : ready > deadline
        ? "Results too late"
        : balance < cost
          ? "Short on funds"
          : null;
  const reserved = reason ? 0 : cost;
  return {
    sample: true,
    currency: "INR",
    month: "2026-12",
    request,
    audit,
    channels,
    media: budget - balance,
    balance,
    held: balance - reserved,
    experiment: { edit, cost, ready, reason, reserved },
  };
}
