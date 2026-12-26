// The agent screen. The Python agent does the work; this file tells it as a story:
// the situation, a guess from the viewer, the agent's answer, then the proof.
import "./agent.css";

const $ = (id) => document.getElementById(id);
const esc = (x) =>
  String(x ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const dollars = (x) => "$" + x.toLocaleString("en-US", { maximumFractionDigits: 2 });
const usd = (cents) => dollars(cents / 100);
const unitPrice = (x) => "$" + x.toFixed(2);
const pct = (bad, of) => +((100 * bad) / of).toFixed(1) + "%";
const words = (x) => String(x ?? "").replace(/_/g, " ");
const plural = (n, one, many = one + "s") => n + " " + (n === 1 ? one : many);
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const COLORS = ["#cefb68", "#96bcff", "#f6bd76", "#bea4fa", "#7fe0c4"];
// key, label while working, label when done
const STEPS = [
  ["gather", "Pull the sales reports", "Pulled the reports"],
  ["extract", "Read the client's rules", "Read the rules"],
  ["metrics", "Work out cost per order", "Did the maths"],
  ["requirements", "Watch the videos", "Watched the videos"],
  ["candidates", "Rule out rule-breakers", "Ruled out rule-breakers"],
  ["allocate", "Split the money", "Split the money"],
  ["comparisons", "Plan the next test", "Looked at tests"],
  ["write", "Check every number", "Checked every number"],
];
const mediaUrl = (path) => "./api/media/" + path.replace(/^media\//, "");

export function campaignAgent({ openModal, inspect, draw }) {
  let cases = [],
    picked,
    guess = null,
    status = null,
    controller,
    ctx,
    steps = {},
    result = null,
    live = false;

  const request = () => picked?.request;
  const story = () => ctx.story;
  const adName = (id) => ctx?.story.ads[id]?.[0] ?? id;
  const city = (id) => ctx?.scopes[id]?.region ?? id;
  const limit = () => Number($("aLimit").value);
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
      .replace(/scope_\d+( \([^)$]*\))?/g, (m) => city(m.split(" ")[0]));

  // ---------------------------------------------------------- the situation
  const perAd = () =>
    Object.keys(ctx.ads).map((id) => ({
      id,
      rows: Object.values(ctx.deliveries)
        .filter((d) => d.ad === id)
        .sort((a, b) => city(a.scope).localeCompare(city(b.scope))),
    }));

  function adCards() {
    const ads = perAd();
    const costs = ads.flatMap((a) => a.rows.filter((r) => r.orders).map((r) => r.spend / r.orders));
    const cheapest = Math.min(...costs);
    $("ads").style.setProperty("--n", ads.length);
    $("ads").innerHTML = ads
      .map(({ id, rows }) => {
        const ad = ctx.ads[id];
        const best = rows.some((r) => r.orders && r.spend / r.orders === cheapest);
        const media = ad.media
          ? `<video src="${esc(mediaUrl(ad.media))}" muted loop autoplay playsinline></video>`
          : `<div class="textad"><p>${esc(ad.copy)}</p><span>${esc(ad.cta)}</span></div>`;
        const table = rows
          .map((r) => {
            if (!r.orders)
              return `<tr><th>${esc(city(r.scope))}</th><td colspan="2">results not in yet</td></tr>`;
            const back = r.bad == null ? "not in yet" : `${pct(r.bad, r.of)} ${story().bad}`;
            return `<tr><th>${esc(city(r.scope))}</th><td><b>${unitPrice(r.spend / r.orders)}</b> per ${story().unit}</td><td>${esc(back)}</td></tr>`;
          })
          .join("");
        const [name, note] = story().ads[id];
        return `<button class="ad" data-ad="${esc(id)}" aria-pressed="${guess === id}">
          <span class="screen">${media}${best ? '<em class="cheap">Cheapest</em>' : ""}<em class="yours">Your pick</em></span>
          <span class="who"><strong>${esc(name)}</strong><small>${esc(note)}</small></span>
          <table>${table}</table></button>`;
      })
      .join("");
    for (const card of $("ads").children)
      card.onclick = () => {
        guess = guess === card.dataset.ad ? null : card.dataset.ad;
        for (const other of $("ads").children)
          other.setAttribute("aria-pressed", String(other.dataset.ad === guess));
        hint();
        if (steps.allocate && !controller) verdict();
      };
  }
  function hint() {
    $("pickHint").textContent = guess
      ? `Your guess: ${adName(guess)}. Now see what the agent does.`
      : "First, guess: which ad would you fund? Click one.";
  }

  function inputs() {
    const r = request();
    if (!r) return;
    const funds = dollars(Number($("aBudget").value));
    $("aFunds").value = funds;
    $("aCeiling").value = limit() + "%";
    $("aAsOf").value = $("aCutoff").value + " Dec";
    $("limitName").textContent = "Max. " + words(r.secondary_metric);
    $("situation").innerHTML = esc(story().pitch).replace("{budget}", `<b>${funds}</b>`);
    $("rules").innerHTML = story()
      .rules.map((rule) => `<li>${esc(rule.replace("{limit}", limit()))}</li>`)
      .join("");
    let text = r.question
      .replace(dollars(Number(r.budget_usd)), funds)
      .replace(new RegExp("\\b" + Number(r.secondary_limit_pct) + "%"), limit() + "%");
    let html = esc(text);
    const read = steps.extract?.data.texts.find((t) => t.field === "question");
    for (const rule of read?.rules || [])
      for (const q of rule.quotes) html = html.replace(esc(q.text), (m) => `<mark>${m}</mark>`);
    $("question").innerHTML = html;
  }

  function reset() {
    controller?.abort();
    controller = null;
    steps = {};
    result = null;
    ctx = picked;
    $("run").hidden = true;
    $("proof").open = false;
    $("runOffline").disabled = false;
    $("runAgent").disabled = !status?.llm.ready;
  }
  function choose(item) {
    picked = item;
    guess = null;
    reset();
    const r = item.request;
    $("aBudget").max = Math.max(3000, r.budget_usd * 2);
    $("aBudget").value = r.budget_usd;
    $("aLimit").value = r.secondary_limit_pct;
    $("aCutoff").value = r.as_of.slice(-2);
    for (const b of $("cases").children)
      b.setAttribute("aria-checked", String(b.dataset.id === item.case_id));
    inputs();
    adCards();
    hint();
  }

  // ------------------------------------------------------------- the answer
  function metric(ad, scope) {
    return steps.metrics?.data.deliveries.find((m) => m.ad_id === ad && m.scope_id === scope);
  }

  // The agent's reason codes, in words a client would use.
  function why(r) {
    const m = metric(r.ad_id, r.scope_id);
    if (r.reason.includes("pending")) {
      const day = r.detail.match(/\d{4}-\d{2}-(\d{2})/)?.[1];
      return `The results are not final${day ? ` until ${+day} Dec` : ""}, so it won't bet on them yet.`;
    }
    if (r.reason === "secondary_fail" && m)
      return `${pct(m.secondary_numerator, m.secondary_denominator)} of ${story().units} were ${story().bad}. The client's limit is ${limit()}%.`;
    if (r.reason.startsWith("creative")) {
      const check = steps.requirements?.data.checks.find((c) => c.ad_id === r.ad_id && c.satisfied === false);
      const seconds = check?.detail.match(/first appears at 00:(\d\d\.\d\d)/)?.[1];
      if (check?.detail.includes("Text-only")) return `It is a text ad, so it cannot show ${story().shot}.`;
      if (seconds)
        return `It watched the video: ${story().shot} first appears at ${Number(seconds)} seconds. The client wants it in the first second.`;
      return named(check?.detail ?? r.detail);
    }
    return named(r.detail || words(r.reason));
  }

  function guessReview(alloc) {
    if (!guess) return "";
    const got = alloc.lines.filter((l) => l.ad_id === guess).reduce((n, l) => n + l.amount_cents, 0);
    const no = alloc.rejected.filter((r) => r.ad_id === guess && r.reason !== "no_remaining_room");
    const name = adName(guess);
    let tone = "good",
      text = `Good pick. The agent gives ${name} ${usd(got)}.`;
    if (got && no.length) {
      tone = "half";
      text = `Half right. ${name} gets ${usd(got)}, but it is refused in ${no.map((r) => city(r.scope_id)).join(" and ")}.`;
    } else if (!got && no.length) {
      tone = "bad";
      text = `The agent refused your pick, ${name}. ${why(no[0])}`;
    } else if (!got) {
      tone = "half";
      text = `${name} passed the rules, but better ads used up the money.`;
    }
    return `<p class="guess ${tone}">${esc(text)}</p>`;
  }

  function verdict() {
    const alloc = steps.allocate?.data.result;
    if (!alloc) {
      $("verdict").innerHTML = "";
      return;
    }
    const funded = alloc.lines.reduce((n, l) => n + l.amount_cents, 0);
    const held = alloc.unallocated_cents;
    const pending = alloc.rejected.some((r) => r.reason.includes("pending"));
    const headline = !funded
      ? "Fund nothing yet."
      : held
        ? `Spend ${usd(funded)}. Keep ${usd(held)}.`
        : `Spend the full ${usd(funded)}.`;
    const reason = !held
      ? ""
      : pending
        ? "Some results are not final, so the agent will not bet that money on them."
        : "Every ad that passes the rules has reached its spending limit, so the rest stays unspent.";
    const lines = alloc.lines
      .map((l, i) => {
        const m = metric(l.ad_id, l.scope_id);
        const facts = m
          ? `${unitPrice(m.spend_cents / 100 / m.outcome_count)} per ${story().unit} · ${pct(m.secondary_numerator, m.secondary_denominator)} ${story().bad} · passes every rule`
          : "";
        return `<li style="--c:${COLORS[i % COLORS.length]}"><button data-ad="${esc(l.ad_id)}" title="Review this video frame by frame">${thumb(l.ad_id)}
          <span><b>${esc(adName(l.ad_id))} <i>in ${esc(city(l.scope_id))}</i></b><small>${esc(facts)}</small></span>
          <strong>${usd(l.amount_cents)}</strong></button></li>`;
      })
      .join("");
    const refused = alloc.rejected
      .filter((r) => r.reason !== "no_remaining_room")
      .map(
        (r) => `<li>${thumb(r.ad_id)}<div><b>${esc(adName(r.ad_id))} <i>in ${esc(city(r.scope_id))}</i></b><p>${esc(why(r))}</p></div></li>`,
      )
      .join("");
    const test = steps.comparisons?.data.items.find((c) => c.status === "proposed");
    const next = test
      ? `<div class="next"><h3>What to test next</h3><p>Change only the ${esc(test.varied.join(", "))} on <b>${esc(adName(test.extra.base_ad_id))}</b> and compare.${
          test.estimated_cost_cents != null
            ? ` It costs ${usd(test.estimated_cost_cents)}, which ${test.fits_budget ? "fits inside the money kept back" : "is more than the money left"}.`
            : ""
        }</p></div>`
      : "";
    const u = result?.usage;
    const footer = u
      ? `<p class="footer">Done in ${result.seconds}s. ${
          u.calls
            ? `${plural(u.calls, "call")} to Amazon Nova${u.ledger?.spent_usd != null ? `, $${u.ledger.spent_usd.toFixed(4)}` : ""}.`
            : live
              ? "Nova had answered this exact request before, so it cost nothing."
              : "The AI model was off, so the client's message was not read and no video rule was checked."
        } <button id="saveTrace">Download the full evidence</button></p>`
      : "";
    $("verdict").innerHTML = `${guessReview(alloc)}
      <h2>${headline}</h2>${reason ? `<p class="reason">${reason}</p>` : ""}
      <div class="split">${alloc.lines
        .map((l, i) => `<span style="flex:${l.amount_cents};background:${COLORS[i % COLORS.length]}"></span>`)
        .join("")}<span class="rest" style="flex:${held}"></span></div>
      <div class="answer">
        <div><h3>Where the money goes</h3><ul class="funded">${lines || "<li>Nothing passes every rule.</li>"}</ul></div>
        <div><h3>What it refused</h3><ul class="refused">${refused || "<li>Nothing was refused.</li>"}</ul></div>
      </div>${next}${footer}`;
    for (const button of $("verdict").querySelectorAll("[data-ad]"))
      button.onclick = () => {
        const ad = ctx.ads[button.dataset.ad];
        if (ad.media) inspect({ name: adName(button.dataset.ad), url: mediaUrl(ad.media), format: "MP4" });
        else openModal(adName(button.dataset.ad), `<p>${esc(ad.copy)}</p><p><b>${esc(ad.cta)}</b></p>`);
      };
    if ($("saveTrace")) $("saveTrace").onclick = download;
  }

  // -------------------------------------------------------------- the proof
  const ruleItem = (r) =>
    `<li><span class="tag ${r.model ? "nova" : ""}">${r.model ? "AI read this" : "Template"}</span><b>${esc(words(r.kind))}</b><q>${esc(r.quotes[0]?.text)}</q></li>`;
  const detail = {
    gather(s) {
      const x = s.selected;
      const reports = x.outcome_reports.length + x.secondary_reports.length;
      return [
        `${plural(x.deliveries.length, "ad run")} and ${plural(reports, "result report")}${s.excluded.length ? `. ${plural(s.excluded.length, "report")} ignored for arriving too late` : ""}.`,
        `<ul>${s.excluded
          .map((e) => `<li class="bad"><code>${esc(e.source_id)}</code> ignored: ${esc(words(e.reason))} (${esc(e.detail || "")})</li>`)
          .join("")}</ul>`,
      ];
    },
    extract(s) {
      const rules = s.texts
        .flatMap((t) => t.rules.map((rule) => ({ ...rule, model: !["local", "offline"].includes(t.route) })))
        .filter((rule) => rule.kind !== "other");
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
        s.texts.some((t) => t.status === "offline")
          ? "The AI model was off, so the client's message was not read."
          : `${plural(rules.length, "rule")}, each tied to the sentence it came from${caught.length ? `. <b class="caught">${plural(caught.length, "AI claim")} rejected</b> for not matching the source` : ""}.`,
        `<ul>${caught.map((c) => `<li class="bad"><span class="tag">Rejected</span>${esc(c)}</li>`).join("")}${rules.map(ruleItem).join("")}</ul>`,
      ];
    },
    metrics(s) {
      return [
        "Cost per order and the client's limit, from the reports only.",
        `<table><tr><th>Ad</th><th>City</th><th>Cost per ${esc(story().unit)}</th><th>${esc(words(request().secondary_metric))}</th></tr>${s.deliveries
          .map((m) => {
            const cost = m.outcome_count ? unitPrice(m.spend_cents / 100 / m.outcome_count) : m.outcome_status;
            const known = m.secondary_status === "confirmed";
            const rate = known ? pct(m.secondary_numerator, m.secondary_denominator) : m.secondary_status;
            const over = known && (100 * m.secondary_numerator) / m.secondary_denominator > limit();
            return `<tr><td>${esc(adName(m.ad_id))}</td><td>${esc(city(m.scope_id))}</td><td>${esc(cost)}</td><td class="${over ? "bad" : ""}">${esc(rate)}</td></tr>`;
          })
          .join("")}</table>`,
      ];
    },
    requirements(s) {
      if (!s.checks.length) return ["This client set no rule about what the video must show.", ""];
      const seen = new Map(s.observations.map((o) => [o.obs_id, o]));
      // One card per ad and verdict, however many cities share it.
      const cards = [...new Map(s.checks.map((c) => [c.ad_id + c.satisfied, c])).values()];
      return [
        `${plural(cards.length, "ad")} checked against the client's video rule, using real frames.`,
        `<div class="checks">${cards
          .map((c) => {
            const o = c.observation_ids.map((id) => seen.get(id)).find((o) => o?.asset_path);
            const verdict = c.satisfied === true ? "pass" : c.satisfied === false ? "fail" : "unsure";
            return `<figure class="${verdict}">${thumb(c.ad_id, (o?.start_ms ?? 0) / 1000 + 0.4)}<figcaption><b>${esc(adName(c.ad_id))}</b><span class="badge">${verdict}</span><p>${esc(named(c.detail))}</p></figcaption></figure>`;
          })
          .join("")}</div>`,
      ];
    },
    candidates(s) {
      const ok = s.candidates.filter((c) => c.fundable).length;
      return [
        `${ok} of ${s.candidates.length} ad and city pairs can be funded.`,
        `<ul>${s.candidates
          .map((c) => `<li class="${c.fundable ? "good" : "bad"}"><b>${esc(adName(c.ad_id))}</b> in ${esc(city(c.scope_id))}: ${c.fundable ? "eligible" : esc(c.blockers.map(words).join(", "))}</li>`)
          .join("")}</ul>`,
      ];
    },
    allocate(s) {
      return [
        "Cheapest passing ad first, up to each limit, in exact cents.",
        `<ul>${s.result.notes
          .map((n) => `<li>${esc(named(n.replace(/(ad_\d+)\/(scope_\d+)/, "$1 in $2")))}</li>`)
          .join("")}</ul>`,
      ];
    },
    comparisons(s) {
      if (!s.items.length) return ["This client did not ask for a test, and none has run yet.", ""];
      return [
        `${plural(s.items.filter((c) => c.status === "analyzed").length, "past A/B test")} read, ${plural(s.items.filter((c) => c.status === "proposed").length, "new test")} designed.`,
        s.items
          .map((c) => `<div class="test"><span class="tag">${esc(c.status)}</span><b>${esc(c.varied.join(", "))}</b><p>${esc(named(c.finding || c.decision_rule))}</p></div>`)
          .join(""),
      ];
    },
    write(s) {
      return [
        s.accepted
          ? "Every number in the explanation traces to a source."
          : esc("Draft incomplete: " + s.problems.join("; ")),
        result?.row.rationale ? `<p class="rationale">${esc(named(result.row.rationale))}</p>` : "",
      ];
    },
  };

  function proof() {
    const open = new Set([...$("feed").querySelectorAll("details[open]")].map((d) => d.dataset.key));
    $("feed").innerHTML = STEPS.filter(([key]) => steps[key])
      .map(([key, , done]) => {
        const s = steps[key];
        const [summary, body] = detail[key](s.data);
        const show = open.has(key) || key === "requirements";
        return `<li><h3>${done}</h3><p>${summary}</p>${body ? `<details data-key="${key}" ${show ? "open" : ""}><summary>Details</summary>${body}</details>` : ""}</li>`;
      })
      .join("");
  }

  function pipeline() {
    const running = !!controller;
    const next = STEPS.findIndex(([key]) => !steps[key]);
    $("pipeline").innerHTML = STEPS.map(([key, doing, done], i) => {
      const state = steps[key] ? "done" : running && i === next ? "running" : "waiting";
      return `<li class="${state}"><span>${state === "done" ? "✓" : i + 1}</span>${steps[key] ? done : doing}</li>`;
    }).join("");
  }

  function download() {
    const blob = new Blob([JSON.stringify({ context: ctx, steps, result }, null, 2)], {
      type: "application/json",
    });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "adpilot-" + picked.case_id + "-evidence.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 2000);
  }

  // ------------------------------------------------------------------ run
  function apply(event) {
    if (event.type === "case") {
      ctx = event.context;
      live = event.live;
    }
    if (event.type === "step" && event.step.step !== "row")
      steps[event.step.step] = { at: event.at, data: event.step };
    if (event.type === "done") result = event;
    if (event.type === "error") openModal("The agent stopped", `<p>${esc(event.message)}</p>`);
    pipeline();
    if (event.step?.step === "extract") inputs();
    if (steps.gather) proof();
  }

  async function run(mode) {
    reset();
    controller = new AbortController();
    const { signal } = controller;
    $("runAgent").disabled = $("runOffline").disabled = true;
    $("verdict").innerHTML = "";
    $("feed").innerHTML = "";
    $("run").hidden = false;
    inputs();
    pipeline();
    $("run").scrollIntoView({ behavior: "smooth", block: "start" });
    // Results can arrive all at once; show them one at a time so each step can be read.
    let shown = Promise.resolve();
    const receive = (event) => {
      shown = shown.then(async () => {
        if (signal.aborted) return;
        apply(event);
        if (event.type === "step") await sleep(420);
      });
    };
    try {
      const response = await fetch("./api/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal,
        body: JSON.stringify({
          case_id: picked.case_id,
          mode,
          budget: Number($("aBudget").value),
          limit: limit(),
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
      await shown;
    } catch (error) {
      if (!signal.aborted) openModal("The agent stopped", `<p>${esc(error.message)}</p>`);
    } finally {
      if (controller?.signal === signal) {
        controller = null;
        $("runOffline").disabled = false;
        $("runAgent").disabled = !status?.llm.ready;
        pipeline();
        verdict();
        $("verdict").scrollIntoView({ behavior: "smooth", block: "nearest" });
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
      return;
    }
    const llm = status.llm;
    $("llm").className = "llm " + (llm.ready ? "on" : "off");
    $("llm").textContent = llm.ready ? "Live · " + llm.model + " on AWS" : "Model sign-in needed. " + llm.hint;
    $("runAgent").disabled = !llm.ready;
    $("runOffline").disabled = false;
    if (!picked) {
      $("cases").replaceChildren(
        ...cases.map((c) => {
          const b = document.createElement("button");
          b.setAttribute("role", "radio");
          b.dataset.id = c.case_id;
          b.innerHTML = `<img alt="" src="./${esc(c.brand.toLowerCase())}.jpg"><span><b>${esc(c.brand)}</b> ${esc(c.story.tab)}</span>`;
          b.onclick = () => choose(c);
          return b;
        }),
      );
      choose(cases[0]);
      draw();
    }
  }

  for (const id of ["aBudget", "aLimit", "aCutoff"])
    $(id).oninput = () => {
      if (steps.gather) reset(); // the shown answer no longer matches the controls
      inputs();
    };
  $("runAgent").onclick = () => run("live");
  $("runOffline").onclick = () => run("offline");
  $("llm").onclick = connect;
  return connect;
}
