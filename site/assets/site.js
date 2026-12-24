/* The demo replays these. They are what `ultra check` printed for the pool and
   for five of the broken copies scripts/check_broken.py makes, on connection 0.
   tests/docs/run.sh makes them again and fails if the checker's words differ. */
const RECORDED = /* RECORDED */ {
  "pass": "EXPERIMENTAL compiler:accepted jit:not-run states:600 exhaustive:true",
  "broken": {
    "query_before_login": "ultra-native: invariant violated: no_query_before_login_0\ntrace: init -> CONNECT_0 -> SEND_0(1,1)\nsource: `/tmp/broken-pool/query_before_login_0.ultra` original-line:101",
    "release_with_open_tx": "ultra-native: invariant violated: idle_has_no_tx_0\ntrace: init -> CONNECT_0 -> LOGIN_OK_0 -> LEASE_0(1) -> SEND_0(1,1) -> DONE_0(1,1) -> RELEASE_0(1)\nsource: `/tmp/broken-pool/release_with_open_tx_0.ultra` original-line:104",
    "second_caller_sends": "ultra-native: invariant violated: one_caller_at_a_time_0\ntrace: init -> CONNECT_0 -> LOGIN_OK_0 -> LEASE_0(1) -> SEND_0(2,1)\nsource: `/tmp/broken-pool/second_caller_sends_0.ultra` original-line:106",
    "result_to_wrong_query": "ultra-native: invariant violated: result_matches_query_0\ntrace: init -> CONNECT_0 -> LOGIN_OK_0 -> LEASE_0(1) -> DONE_0(1,0)\nsource: `/tmp/broken-pool/result_to_wrong_query_0.ultra` original-line:107",
    "lease_a_closed_connection": "ultra-native: invariant violated: closed_stays_closed_0\ntrace: init -> LEASE_0(1)\nsource: `/tmp/broken-pool/lease_a_closed_connection_0.ultra` original-line:112"
  }
};

const RULES = [
  { id: "query_before_login", rule: "No query is sent before login completes.",
    change: "The send step no longer checks that the connection is logged in and leased." },
  { id: "release_with_open_tx", rule: "A connection never returns to the pool with a transaction open.",
    change: "The release step no longer checks for an open transaction." },
  { id: "second_caller_sends", rule: "Only one caller at a time uses a connection.",
    change: "The send step no longer checks who holds the connection." },
  { id: "result_to_wrong_query", rule: "Each result goes to the query that asked for it.",
    change: "The receive step no longer compares the result’s ticket with the query’s." },
  { id: "lease_a_closed_connection", rule: "A closed connection is never reused.",
    change: "The lease step now accepts closed connections as well as idle ones. Every connection starts out closed." },
];

/* What each transition means. c is the connection. */
const PLAIN = {
  CONNECT: (c) => `Connection ${c} starts to open.`,
  LOGIN_OK: (c) => `Postgres accepts the login on connection ${c}.`,
  LEASE: (c, who) => `Caller ${who} takes connection ${c}.`,
  SEND: (c, who, ticket) => `Caller ${who} sends a query on connection ${c} with ticket ${ticket}.`,
  DONE: (c, ticket, open) => `A result with ticket ${ticket} arrives on connection ${c}. ${open === "1" ? "A transaction is now open." : "No transaction is open."}`,
  RELEASE: (c, who) => `Caller ${who} gives connection ${c} back.`,
  CLOSE: (c) => `Connection ${c} closes.`,
};

const el = (tag, props = {}, ...kids) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids);
  return node;
};

/* Copy buttons */
for (const figure of document.querySelectorAll(".code[data-copy]")) {
  const button = el("button", { type: "button", className: "copy" }, "Copy");
  const status = el("span", { className: "sr" });
  status.setAttribute("role", "status");
  const name = figure.querySelector("figcaption span").textContent;
  button.setAttribute("aria-label", `Copy ${name}`);
  let timer;
  button.addEventListener("click", async () => {
    let copied = true;
    try {
      await navigator.clipboard.writeText(figure.querySelector("code").textContent);
    } catch {
      copied = false;
      getSelection().selectAllChildren(figure.querySelector("code"));
    }
    button.textContent = copied ? "Copied" : "Selected";
    status.textContent = copied ? "Copied" : "Copying was blocked, so the text is selected instead.";
    clearTimeout(timer);
    timer = setTimeout(() => { button.textContent = "Copy"; status.textContent = ""; }, 2000);
  });
  figure.querySelector("figcaption").append(button, status);
}

/* Contents list: mark the section being read */
const links = [...document.querySelectorAll(".toc a")];
if (links.length) {
  const heads = links.map((a) => document.getElementById(a.hash.slice(1)));
  const mark = () => {
    let now = heads.findLastIndex((h) => h.getBoundingClientRect().top < innerHeight * 0.3);
    if (scrollY > 0 && innerHeight + scrollY >= document.documentElement.scrollHeight - 4) now = links.length - 1;
    links.forEach((a, i) => (i === now ? a.setAttribute("aria-current", "true") : a.removeAttribute("aria-current")));
  };
  addEventListener("scroll", mark, { passive: true });
  addEventListener("resize", mark);
  mark();
}

/* Phone menu: Escape closes it and returns focus */
const menu = document.querySelector(".menu");
menu?.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || !menu.open) return;
  menu.open = false;
  menu.querySelector("summary").focus();
});

/* Demo */
const parse = (output) => ({
  steps: output.match(/^trace: init -> (.*)$/m)?.[1].split(" -> ") ?? [],
  invariant: output.match(/invariant violated: (\w+)/)?.[1],
  complete: /states:\d+ exhaustive:true/.test(output),
  states: output.match(/states:(\d+)/)?.[1],
});
const explain = (step) => {
  const [, name, connection, args] = step.match(/^([A-Z_]+)_(\d+)(?:\((.*)\))?$/) ?? [];
  return PLAIN[name]?.(connection, ...(args ?? "").split(",")) ?? "";
};

const demo = document.querySelector("[data-demo]");
if (demo) {
  let picked = 0, broken = false, at = 0;
  const choices = el("fieldset", {}, el("legend", {}, "Pick a rule"));
  RULES.forEach((r, i) => {
    const input = el("input", { type: "radio", name: "rule", checked: i === 0 });
    input.addEventListener("change", () => { picked = i; at = 0; draw(); });
    choices.append(el("label", {}, input, el("span", {}, r.rule)));
  });
  const keep = el("button", { type: "button" }, "Rule in place");
  const cut = el("button", { type: "button", className: "break" }, "Break the rule");
  keep.addEventListener("click", () => { broken = false; at = 0; draw(); });
  cut.addEventListener("click", () => { broken = true; at = 0; draw(); });
  const change = el("p", { className: "change" });
  const verdict = el("div", { className: "verdict" });
  verdict.setAttribute("role", "status");
  const stage = el("div");
  const say = (title, text, bad) => {
    verdict.classList.toggle("bad", !!bad);
    verdict.replaceChildren(el("strong", {}, title), el("span", {}, text));
  };
  const raw = (output) => el("details", { className: "raw" }, el("summary", {}, "Show the recorded output"), el("pre", { tabIndex: 0 }, output));

  function draw(focus) {
    const rule = RULES[picked];
    keep.setAttribute("aria-pressed", String(!broken));
    cut.setAttribute("aria-pressed", String(broken));
    change.textContent = broken ? rule.change : "The pool model as shipped, with every check in place.";
    const output = broken ? RECORDED.broken[rule.id] : RECORDED.pass;
    const result = parse(output);
    if (!broken) {
      if (result.complete) say("No way to break it", `The checker visited every one of ${result.states} states, and all the rules held.`);
      else say("This check was incomplete", "The checker did not visit every state, so this is not a proof.", true);
      stage.replaceChildren(raw(output));
      return;
    }
    const last = result.steps.length - 1;
    if (at === last) say(`Rule broken at step ${at + 1}`, `The checker reports ${result.invariant}.`, true);
    else say(`Step ${at + 1} of ${last + 1}`, "Nothing is wrong yet.");
    const list = el("ol", { className: "steps" }, ...result.steps.map((call, i) => {
      const button = el("button", { type: "button" }, el("span", {}, String(i + 1)), el("code", {}, call), el("small", {}, explain(call)));
      if (i === at) button.setAttribute("aria-current", "step");
      button.addEventListener("click", () => { at = i; draw("step"); });
      return el("li", { className: `${i > at ? "ahead" : ""} ${i === last ? "broke" : ""}`.trim() }, button);
    }));
    const back = el("button", { type: "button", className: "button", disabled: at === 0 }, "Back");
    const next = el("button", { type: "button", className: "button primary", disabled: at === last }, "Next step");
    back.addEventListener("click", () => { at--; draw("back"); });
    next.addEventListener("click", () => { at++; draw("next"); });
    const rawBox = raw(output);
    rawBox.open = !!stage.querySelector("details")?.open;
    stage.replaceChildren(list, ...(last ? [el("div", { className: "actions" }, back, next)] : []), rawBox);
    if (focus === "step") list.querySelector("[aria-current]").focus();
    if (focus === "next") (next.disabled ? back : next).focus();
    if (focus === "back") (back.disabled ? next : back).focus();
  }
  const group = el("div", { className: "switch" }, keep, cut);
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", "Model version");
  demo.replaceChildren(
    el("div", { className: "demo-head" }, el("strong", {}, "Break a pool rule"), el("span", {}, "Replays recorded ultra check output")),
    choices, el("div", { className: "demo-body" }, group, change, verdict, stage));
  draw();
}
