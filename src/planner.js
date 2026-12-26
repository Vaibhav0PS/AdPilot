import "./planner.css";
import { allocate, brief } from "./allocate.js";

const $ = (id) => document.getElementById(id);
const number = (x) => x.toLocaleString("en-IN", { maximumFractionDigits: 2 });
const money = (x) => "₹" + number(x);
const colors = {
  Shorts: "#cefb68",
  Stories: "#96bcff",
  Reels: "#f6bd76",
  Test: "#bea4fa",
  Held: "#55585b",
};

export function planner(openModal, inspect) {
  let clip, plan;
  const parameters = ["budget", "ceiling", "cutoff"];
  function recalculate() {
    const request = { ...brief };
    for (const id of parameters) request[id] = Number($(id).value);
    const { budget, ceiling, cutoff, trial } = request;
    const edit = clip.data?.experiment;
    plan = allocate(request, undefined, edit);
    const { channels, experiment, held, media, balance } = plan;
    $("funds").value = money(budget);
    $("limit").value = ceiling + "%";
    $("asOf").value = cutoff + " Dec";
    $("totals").innerHTML = [
      ["Media", media],
      ["A/B test", experiment.reserved],
      ["Held back", held],
    ]
      .map(
        ([name, n]) =>
          `<div><span>${name}</span><strong>${money(n)}</strong></div>`,
      )
      .join("");
    const segments = {
      ...Object.fromEntries(channels.map((c) => [c.name, c.amount])),
      Test: experiment.reserved,
      Held: held,
    };
    for (const el of $("allocationBar").children) {
      el.style.width = (100 * segments[el.dataset.key]) / budget + "%";
      el.title = el.dataset.key + "  " + money(segments[el.dataset.key]);
    }
    $("decisions").innerHTML =
      '<div class="channel headingRow"><span>Channel</span><span>Clicks</span><span>Cost / order</span><span>Returns</span><span>Allocation</span></div>' +
      channels
        .map(
          (c) => `<div class="channel">
        <div><i style="background:${colors[c.name]}"></i>${c.name}<small>${c.reports.join(" · ") || "No report"}</small></div>
        <span>${number(c.clicks)}</span>
        <span>${c.cpo === null ? "—" : money(c.cpo)}</span>
        <span class="${c.blocked ? "warn" : ""}">${c.rate === null ? "—" : number(c.rate) + "%"}<small>${c.blocked || "Within limit"}</small></span>
        <div>${money(c.amount)}<small>${c.blocked ? "Excluded" : "Cap " + money(c.cap)}</small></div>
      </div>`,
        )
        .join("");
    const { cost, ready, reason } = experiment;
    $("trial").innerHTML =
      `<div class="row"><h2>Creative A/B test</h2><b class="${reason ? "warn" : ""}">${reason || "Funded · " + money(cost)}</b></div>
      <p>${edit ? edit.edit : "Waiting for video review…"}</p>
      <div class="math">${money(trial.perArm)} × 2 + ${money(trial.fee)} setup = ${money(cost)} &nbsp; · &nbsp; ${money(balance)} available</div>
      <small>${trial.liveDays} days live + ${trial.reportingDays} days reporting &nbsp; / &nbsp; Results on ${ready} Dec &nbsp; / &nbsp; Deadline 25 Dec</small>`;
  }
  for (const id of parameters) $(id).oninput = recalculate;
  for (const [name, color] of Object.entries(colors)) {
    const segment = document.createElement("div");
    segment.style.background = color;
    segment.dataset.key = name;
    $("allocationBar").append(segment);
  }
  $("resetBrief").onclick = () => {
    for (const id of parameters) $(id).value = brief[id];
    recalculate();
  };
  $("backToEdit").onclick = inspect;
  $("evidence").onclick = () =>
    openModal(
      "Delivery reports",
      `<p>Simulated data for India · Prospecting<br>Decision date · ${plan.request.cutoff} December 2026</p>` +
        plan.audit
          .map(
            (r) => `<div class="sourceRow">
      <div class="row"><b>${r.id} · ${r.channel}</b><span>${r.day} Dec</span></div>
      <p>${money(r.spend)} spent · ${number(r.orders)} orders · ${r.returns} returns<br>
      ${money(r.spend / r.orders)} per order · <b class="${r.reason === "Included" ? "" : "warn"}">${r.reason}</b></p></div>`,
          )
          .join("") +
        "<p>Pool eligible reports by channel, then divide total spend and total returns by total orders. Apply the return limit before ranking channels.</p>",
    );
  $("savePlan").onclick = () => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(
      new Blob([JSON.stringify({ video: clip.name, ...plan }, null, 2)], {
        type: "application/json",
      }),
    );
    link.download = "AdPilot-plan.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 2000);
  };
  return (current) => {
    clip = current;
    const data = current.data;
    $("cutName").textContent = current.name;
    $("cutNote").textContent = data
      ? "Review test at " + number(data.experiment.t) + "s"
      : "Reviewing video…";
    $("cutPreview").src =
      data?.frames.findLast((f) => f.t <= data.experiment.t)?.img ||
      current.poster ||
      "./mark.svg";
    recalculate();
  };
}
