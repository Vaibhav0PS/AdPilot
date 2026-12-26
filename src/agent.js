// The campaign agent screen. The Python agent does the work; this file shows it.
import "./agent.css";

const $ = (id) => document.getElementById(id);
const esc = (x) =>
  String(x ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const usd = (cents) =>
  "$" + (cents / 100).toLocaleString("en-US", { maximumFractionDigits: 2 });
const words = (x) => String(x ?? "").replace(/_/g, " ");
const plural = (n, one, many = one + "s") => n + " " + (n === 1 ? one : many);
const COLORS = ["#cefb68", "#96bcff", "#f6bd76", "#bea4fa", "#7fe0c4"];
const STEPS = [
  ["gather", "Retrieving evidence", "Retrieved the evidence"],
  ["extract", "Reading the request and rules", "Read the request and rules"],
  ["metrics", "Measuring each delivery", "Measured each delivery"],
  ["requirements", "Watching the creatives", "Watched the creatives"],
  ["candidates", "Checking every placement", "Checked every placement"],
  ["allocate", "Splitting the budget", "Split the budget"],
  ["comparisons", "Designing the next test", "Designed the next test"],
  ["write", "Writing and fact-checking", "Wrote the plan and checked it"],
];
const BLOCKERS = {
  secondary_fail: "misses the limit",
  secondary_pending: "limit result still pending",
  secondary_unavailable: "no limit result",
  outcome_pending: "results still pending",
  outcome_unavailable: "no results yet",
  zero_outcomes: "no results",
  ineligible_scope: "placement not approved",
  creative_requirement: "creative fails the client's rule",
  requirement_failed: "creative fails the client's rule",
  requirement_unverified: "creative rule not verified",
  zero_cap: "closed by a spend limit",
  no_remaining_room: "no room left under the cap",
};
const reason = (code) => BLOCKERS[code] || words(code);
const mediaUrl = (path) => "./api/media/" + path.replace(/^media\//, "");

export function campaignAgent({ openModal, inspect, draw }) {
  let cases = [],
    picked,
    status = null,
    controller,
    ctx,
    steps = {},
    result = null,
    live = false;

  const request = () => picked?.request;
  const adName = (id) => {
    const ad = ctx?.ads[id];
    if (!ad) return id;
    const file = ad.media?.split("/").pop().replace(/\.\w+$/, "");
    return ad.brand + " · " + (file ? words(file).replace(/-/g, " ") : "text ad");
  };
  const place = (id) => {
    const s = ctx?.scopes[id];
    return s ? s.region + " " + words(s.channel).replace(/^\w+ /, "") : id;
  };
  const thumb = (adId, seconds = 0.4) => {
    const path = ctx?.ads[adId]?.media;
    return path
      ? `<img class="thumb" alt="" src="./api/frame/${esc(path.replace(/^media\//, ""))}?t=${Number(seconds).toFixed(2)}">`
      : `<span class="thumb text">Aa</span>`;
  };
  // The agent writes record IDs; people read names.
  const named = (text) =>
    String(text ?? "")
      .replace(/^case_\d+: /, "")
      .replace(/ad_\d+/g, (id) => adName(id))
      .replace(/scope_\d+( \([^)$]*\))?/g, (m) => place(m.split(" ")[0]));

  // ---------------------------------------------------------------- inputs
  function choose(item) {
    picked = item;
    controller?.abort();
    const r = item.request;
    $("aBudget").value = r.budget_usd;
    $("aBudget").max = Math.max(3000, r.budget_usd * 2);
    $("aLimit").value = r.secondary_limit_pct;
    $("aCutoff").value = r.as_of.slice(-2);
    for (const b of $("cases").children)
      b.setAttribute("aria-checked", String(b.dataset.id === item.case_id));
    ctx = item;
    steps = {};
    result = null;
    inputs();
    feed();
    verdict();
  }
  function inputs() {
    const r = request();
    if (!r) return;
    $("aFunds").value = "$" + Number($("aBudget").value).toLocaleString("en-US");
    $("aCeiling").value = Number($("aLimit").value) + "%";
    $("aAsOf").value = $("aCutoff").value + " Dec";
    $("limitName").textContent = "Max. " + words(r.secondary_metric);
    let text = r.question;
    const old = "$" + Number(r.budget_usd).toLocaleString("en-US");
    text = text.replace(old, $("aFunds").value);
    text = text.replace(new RegExp("\\b" + Number(r.secondary_limit_pct) + "%"), $("aCeiling").value);
    let html = esc(text);
    const read = steps.extract?.data.texts.find((t) => t.field === "question");
    for (const rule of read?.rules || [])
      for (const q of rule.quotes) html = html.replace(esc(q.text), (m) => `<mark>${m}</mark>`);
    $("question").innerHTML = html;
  }

  const creatives = () =>
    Object.keys(ctx?.ads || {}).filter((id) => ctx.ads[id].media);

  // ------------------------------------------------------------- live feed
  const ruleItem = (r) =>
    `<li><span class="tag ${r.model ? "nova" : ""}">${r.model ? "Nova" : "Template"}</span><b>${esc(words(r.kind))}</b><q>${esc(r.quotes[0]?.text)}</q></li>`;
  const detail = {
    gather(s) {
      const x = s.selected;
      const reports = x.outcome_reports.length + x.secondary_reports.length;
      return [
        `${plural(x.deliveries.length, "delivery", "deliveries")}, ${plural(x.ads.length, "creative")}, ${plural(reports, "result report")}`,
        s.excluded.length
          ? `<ul>${s.excluded
              .map(
                (e) =>
                  `<li class="bad"><code>${esc(e.source_id)}</code> ignored: ${esc(words(e.reason))} ${esc(e.detail || "")}</li>`,
              )
              .join("")}</ul>`
          : "",
      ];
    },
    extract(s) {
      const rules = s.texts
        .flatMap((t) =>
          t.rules.map((rule) => ({ ...rule, model: !["local", "offline"].includes(t.route) })),
        )
        .filter((rule) => rule.kind !== "other"); // background sentences, not rules
      const fromModel = rules.filter((r) => r.model).length;
      const offline = s.texts.some((t) => t.status === "offline");
      // What Python refused to accept from the model.
      const caught = s.texts.flatMap((t) => [
        ...(t.notes || [])
          .filter((n) => n.includes("value dropped"))
          .map((n) => n.replace(/^terms\[\d+\]: value dropped: terms\[\d+\] \([^)]*\)\.values\[\d+\] /, "")),
        ...(t.rejected || [])
          .filter((r) => r.reason === "validation")
          .map((r) => r.detail.replace(/^terms\[\d+\] \([^)]*\): /, "")),
      ]);
      return [
        offline
          ? "Model off: the request was not interpreted"
          : `${plural(rules.length, "rule")} found, ${fromModel} read by Nova${caught.length ? `, <b class="caught">${plural(caught.length, "model claim")} rejected</b>` : ""}`,
        `<ul>${caught
          .map((c) => `<li class="bad"><span class="tag">Rejected</span>${esc(c)}</li>`)
          .join("")}${rules.filter((r) => r.model).map(ruleItem).join("")}</ul>${
          rules.length > fromModel
            ? `<details class="more"><summary>${rules.length - fromModel} more read by local templates</summary><ul>${rules
                .filter((r) => !r.model)
                .map(ruleItem)
                .join("")}</ul></details>`
            : ""
        }`,
      ];
    },
    metrics(s) {
      const name = words(request().secondary_metric);
      return [
        `${plural(s.deliveries.length, "delivery", "deliveries")} scored on cost per outcome and ${name}`,
        `<table><tr><th>Creative</th><th>Placement</th><th>Per outcome</th><th>${esc(name)}</th></tr>${s.deliveries
          .map((m) => {
            const cost = m.outcome_count ? usd(m.spend_cents / m.outcome_count) : m.outcome_status;
            const rate =
              m.secondary_status === "confirmed"
                ? ((100 * m.secondary_numerator) / m.secondary_denominator).toFixed(1) + "%"
                : m.secondary_status;
            const over =
              m.secondary_status === "confirmed" &&
              (100 * m.secondary_numerator) / m.secondary_denominator > Number($("aLimit").value);
            return `<tr><td>${esc(adName(m.ad_id))}</td><td>${esc(place(m.scope_id))}</td><td>${esc(cost)}</td><td class="${over ? "bad" : ""}">${esc(rate)}</td></tr>`;
          })
          .join("")}</table>`,
      ];
    },
    requirements(s) {
      if (!s.checks.length)
        return [`${plural(s.observations.length, "scene")} mapped; no creative rule to verify`, ""];
      const seen = new Map(s.observations.map((o) => [o.obs_id, o]));
      // One card per creative and verdict, however many placements share it.
      const cards = [...new Map(s.checks.map((c) => [c.ad_id + c.satisfied, c])).values()];
      const failed = cards.filter((c) => c.satisfied === false).length;
      return [
        `${plural(cards.length, "video")} checked on real frames, ${failed} failed`,
        `<div class="checks">${cards
          .map((c) => {
            const o = c.observation_ids.map((id) => seen.get(id)).find((o) => o?.asset_path);
            const at = (o?.start_ms ?? 0) / 1000 + 0.4;
            const verdict = c.satisfied === true ? "pass" : c.satisfied === false ? "fail" : "unsure";
            return `<figure class="${verdict}">${thumb(c.ad_id, at)}<figcaption><b>${esc(adName(c.ad_id))}</b><span class="badge">${verdict}</span><p>${esc(named(c.detail))}</p></figcaption></figure>`;
          })
          .join("")}</div>`,
      ];
    },
    candidates(s) {
      const ok = s.candidates.filter((c) => c.fundable).length;
      return [
        `${ok} of ${s.candidates.length} placements can be funded`,
        `<ul>${s.candidates
          .map(
            (c) =>
              `<li class="${c.fundable ? "good" : "bad"}"><b>${esc(adName(c.ad_id))}</b> in ${esc(place(c.scope_id))}: ${c.fundable ? "eligible" : esc(c.blockers.map(reason).join(", "))}</li>`,
          )
          .join("")}</ul>`,
      ];
    },
    allocate(s) {
      const a = s.result;
      const spent = a.lines.reduce((n, l) => n + l.amount_cents, 0);
      return [
        `${usd(spent)} allocated, ${usd(a.unallocated_cents)} held back`,
        `<ul>${a.notes.map((n) => `<li>${esc(n.replace(/ad_\d+\/scope_\d+/, (k) => { const [ad, scope] = k.split("/"); return adName(ad) + " in " + place(scope); }))}</li>`).join("")}</ul>`,
      ];
    },
    comparisons(s) {
      return [
        `${plural(s.items.filter((c) => c.status === "analyzed").length, "past test")} analyzed, ${plural(s.items.filter((c) => c.status === "proposed").length, "new test")} proposed`,
        s.items
          .map((c) => {
            const price =
              c.estimated_cost_cents == null
                ? ""
                : `<p class="price">${usd(c.estimated_cost_cents)} · ${c.fits_budget ? "fits the money held back" : "does not fit the money left"}</p>`;
            return `<div class="test"><span class="tag">${esc(c.status)}</span><b>${esc(c.varied.join(", "))}</b><p>${esc(named(c.finding || c.decision_rule))}</p>${price}</div>`;
          })
          .join(""),
      ];
    },
    write(s) {
      return [
        s.accepted ? "Every number in the text traces to a source" : "Draft incomplete: " + s.problems.join("; "),
        "",
      ];
    },
  };

  function feed() {
    const running = controller && !controller.signal.aborted;
    const next = STEPS.findIndex(([key]) => !steps[key]);
    if (!running && !Object.keys(steps).length) {
      const ads = creatives();
      $("feed").innerHTML = `<li class="empty"><div class="reel">${ads
        .map(
          (id) =>
            `<figure><video src="${esc(mediaUrl(ctx.ads[id].media))}" muted loop autoplay playsinline></video><figcaption>${esc(adName(id))}</figcaption></figure>`,
        )
        .join("")}</div>
        <h2>${ads.length ? plural(ads.length, "video creative") + ". One budget." : "Ready for a brief"}</h2>
        <p>Run the agent and it will pull the reports published by the cutoff, read the client's rules, watch each creative and split the money.</p></li>`;
      return;
    }
    const open = new Set([...$("feed").querySelectorAll("details[open]")].map((d) => d.dataset.key));
    $("feed").innerHTML = STEPS.map(([key, doing, done], i) => {
      const s = steps[key];
      if (!s)
        return `<li class="${running && i === next ? "running" : "waiting"}"><span class="dot"></span><div><h3>${doing}</h3>${
          running && i === next && key === "requirements"
            ? `<div class="scanning">${creatives()
                .map((id) => `<span>${thumb(id, 0.4)}</span>`)
                .join("")}</div>`
            : ""
        }</div></li>`;
      const [summary, body] = detail[key](s.data);
      const show = open.has(key) || ["requirements", "allocate"].includes(key);
      return `<li class="done"><span class="dot"></span><div><h3>${done}<time>${s.at < 0.1 ? "&lt;0.1" : s.at.toFixed(1)}s</time></h3><p>${summary.startsWith("Draft") ? esc(summary) : summary}</p>${body ? `<details data-key="${key}" ${show ? "open" : ""}><summary>Evidence</summary>${body}</details>` : ""}</div></li>`;
    }).join("");
  }

  // ------------------------------------------------------------- the plan
  function verdict() {
    const alloc = steps.allocate?.data.result;
    if (!alloc) {
      $("verdict").innerHTML = `<h2>The plan</h2><p class="subtle">Run the agent to see where the money goes, and what it refuses to fund.</p>`;
      return;
    }
    const budget = alloc.unallocated_cents + alloc.lines.reduce((n, l) => n + l.amount_cents, 0);
    const bar = alloc.lines
      .map((l, i) => `<span style="flex:${l.amount_cents};background:${COLORS[i % COLORS.length]}"></span>`)
      .join("");
    const lines = alloc.lines
      .map(
        (l, i) => `<li><button data-ad="${esc(l.ad_id)}" title="Inspect in Studio">${thumb(l.ad_id)}
          <span><b>${esc(adName(l.ad_id))}</b><small><i style="background:${COLORS[i % COLORS.length]}"></i>${esc(place(l.scope_id))}</small></span>
          <strong>${usd(l.amount_cents)}</strong></button></li>`,
      )
      .join("");
    const refused = alloc.rejected
      .filter((r) => r.reason !== "no_remaining_room")
      .map((r) => {
        // For a creative failure, say what the frames showed.
        const check = steps.requirements?.data.checks.find(
          (c) => c.ad_id === r.ad_id && c.satisfied === false,
        );
        const why = r.reason.startsWith("creative") && check ? named(check.detail) : r.detail || reason(r.reason);
        return `<li>${thumb(r.ad_id)}<div><b>${esc(adName(r.ad_id))}</b> in ${esc(place(r.scope_id))}<small>${esc(why)}</small></div></li>`;
      })
      .join("");
    const rationale = result && named(result.row.rationale);
    const u = result?.usage;
    const cost = u?.ledger?.spent_usd;
    $("verdict").innerHTML = `<h2>The plan</h2>
      <div class="figures"><div><small>Funded</small><b>${usd(budget - alloc.unallocated_cents)}</b></div>
      <div><small>Held back</small><b class="held">${usd(alloc.unallocated_cents)}</b></div></div>
      <div class="split">${bar}<span class="rest" style="flex:${alloc.unallocated_cents}"></span></div>
      <ul class="funded">${lines}</ul>
      ${refused ? `<h3>Refused</h3><ul class="refused">${refused}</ul>` : ""}
      ${rationale ? `<h3>Why</h3><p class="why">${esc(rationale)}</p>` : ""}
      ${result?.flags.length ? `<h3>Needs a human</h3><ul class="refused">${result.flags.map((f) => `<li><small>${esc(words(f))}</small></li>`).join("")}</ul>` : ""}
      ${u ? `<p class="usage">${result.seconds}s · ${
        u.calls
          ? `${plural(u.calls, "new Nova call")}${u.cached ? ", " + u.cached + " reused" : ""} · ${(u.input_tokens + u.output_tokens).toLocaleString("en-US")} tokens${cost != null ? " · $" + cost.toFixed(4) : ""}`
          : live
            ? "Nova's answers reused from an identical earlier run · $0"
            : "model off"
      }</p>
      <button class="outline" id="saveTrace">Download evidence trace</button>` : ""}`;
    for (const button of $("verdict").querySelectorAll("[data-ad]"))
      button.onclick = () => {
        const ad = ctx.ads[button.dataset.ad];
        if (ad.media) inspect({ name: adName(button.dataset.ad), url: mediaUrl(ad.media), format: "MP4" });
        else openModal(adName(button.dataset.ad), `<p>${esc(ad.copy)}</p><p><b>${esc(ad.cta)}</b></p>`);
      };
    if ($("saveTrace")) $("saveTrace").onclick = download;
  }

  function download() {
    const blob = new Blob([JSON.stringify({ context: ctx, steps, result }, null, 2)], {
      type: "application/json",
    });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "adpilot-" + picked.case_id + "-trace.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 2000);
  }

  // ------------------------------------------------------------------ run
  function receive(event) {
    if (event.type === "case") {
      ctx = event.context;
      live = event.live;
    }
    if (event.type === "step" && event.step.step !== "row")
      steps[event.step.step] = { at: event.at, data: event.step };
    if (event.type === "done") result = event;
    if (event.type === "error") openModal("The agent stopped", `<p>${esc(event.message)}</p>`);
    feed();
    if (event.step?.step === "extract") inputs();
    if (event.type === "done" || event.step?.step === "allocate") verdict();
  }

  async function run(mode) {
    controller?.abort();
    controller = new AbortController();
    const { signal } = controller;
    steps = {};
    result = null;
    inputs();
    $("runAgent").disabled = $("runOffline").disabled = true;
    feed();
    verdict();
    try {
      const response = await fetch("./api/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal,
        body: JSON.stringify({
          case_id: picked.case_id,
          mode,
          budget: Number($("aBudget").value),
          limit: Number($("aLimit").value),
          as_of: "2026-12-" + $("aCutoff").value,
        }),
      });
      if (!response.ok) throw new Error((await response.json()).error || response.statusText);
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += value;
        const lines = buffer.split("\n");
        buffer = lines.pop();
        for (const line of lines) if (line) receive(JSON.parse(line));
      }
    } catch (error) {
      if (!signal.aborted) openModal("The agent stopped", `<p>${esc(error.message)}</p>`);
    } finally {
      if (controller?.signal === signal) {
        controller = null;
        $("runOffline").disabled = false;
        $("runAgent").disabled = !status?.llm.ready;
        feed();
        verdict();
      }
    }
  }

  async function connect() {
    try {
      status = await (await fetch("./api/status")).json();
      cases = await (await fetch("./api/cases")).json();
    } catch {
      $("llm").className = "llm off";
      $("llm").textContent = "Agent offline. Start it with: python agent/server.py";
      $("runAgent").disabled = $("runOffline").disabled = true;
      return;
    }
    const llm = status.llm;
    $("llm").className = "llm " + (llm.ready ? "on" : "off");
    $("llm").textContent = llm.ready ? llm.model + " on Amazon Bedrock" : "Model sign-in needed. " + llm.hint;
    $("runAgent").disabled = !llm.ready;
    $("runOffline").disabled = false;
    if (!picked) {
      $("cases").replaceChildren(
        ...cases.map((c) => {
          const b = document.createElement("button");
          b.setAttribute("role", "radio");
          b.dataset.id = c.case_id;
          const first = Object.values(c.ads).find((a) => a.media);
          b.innerHTML = `<img alt="" src="./${esc(c.brand.toLowerCase())}.jpg"><span><b>${esc(c.brand)}</b><small>${esc(c.title.split("·")[1] || "")}</small></span>`;
          b.title = first?.copy || c.brand;
          b.onclick = () => choose(c);
          return b;
        }),
      );
      choose(cases[0]);
    }
  }

  for (const id of ["aBudget", "aLimit", "aCutoff"]) $(id).oninput = inputs;
  $("runAgent").onclick = () => run("live");
  $("runOffline").onclick = () => run("offline");
  $("llm").onclick = connect;
  feed();
  verdict();
  return connect;
}
