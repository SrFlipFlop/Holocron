// Three disposable reading models at /prototype/reading/?variant=A|B|C
const $ = (s) => document.querySelector(s),
  app = $("#app"),
  modal = $("#modal"),
  esc = (x) =>
    String(x ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll('"', "&quot;");
const seed = [
  [
    "The quiet power of retrieval practice",
    "Field Notes",
    "Learning",
    6,
    "A practical way to remember what you read",
    "Closing the book and recalling one idea can leave a stronger memory than a second pass through the same pages.",
    "Two groups spent the same time with a short essay. One read it twice. The other read once, then wrote down what they could remember without looking. The second group struggled during practice, yet recalled more a week later.",
    "Familiar words make rereading feel fluent. That feeling can be a poor guide to what you can explain unaided. The delayed test measured recall of the original material, so transfer to new problems remains an open question.",
    "After seven days the recall group reproduced 68% of the target ideas, compared with 49% for readers who studied the essay twice.",
    "End your next reading session by writing one question from memory.",
  ],
  [
    "When a second reading helps",
    "Margin Review",
    "Learning",
    4,
    "A counterpoint to retrieval practice",
    "A targeted second pass can repair a misunderstanding that recall alone leaves intact.",
    "Readers first drew a diagram from memory. They then reopened only the sections where their diagram differed from the author’s model.",
    "The correction depended on receiving feedback. This study tracked diagram accuracy immediately after revision, a different outcome from delayed recall.",
    "After checking the original diagram, 17 of 24 readers corrected the direction of the feedback loop.",
    "Reopen the paragraph you were least sure about and check your explanation.",
  ],
  [
    "Designing search for half-remembered ideas",
    "Index Journal",
    "Search",
    5,
    "For your personal search project",
    "Remembering where an idea came from can be easier than remembering its exact wording.",
    "Participants searched for a passage they had saved three weeks earlier. They described its surrounding story, publisher or format before naming a term from the text.",
    "A useful search interface supports these cues alongside exact matches. The selected readers kept small libraries, so the results may change at larger scales.",
    "In 18 of 30 sessions, the first usable clue was a publication or topic rather than a phrase from the passage.",
    "Index the publisher and discovery context alongside each summary.",
  ],
  [
    "The cost of a long context window",
    "Systems Lab",
    "Search",
    8,
    "Compare retrieval strategies",
    "More context increased response time, with little improvement on short lookup tasks.",
    "The team replayed a fixed set of questions while varying the number of retrieved passages. The same model answered each question.",
    "Easy questions already had a relevant passage near the top. Additional passages mattered most when an answer needed evidence from two documents.",
    "Median latency rose from 1.2 to 3.8 seconds as we expanded the prompt from four passages to twenty.",
    "Start with four matches and expand when a question spans sources.",
  ],
  [
    "Spacing out a week of study",
    "Field Notes",
    "Learning",
    7,
    "Build a sustainable reading habit",
    "Short sessions spread across a week made it easier to resume a difficult text.",
    "Each session began with a written prediction about the next chapter. Readers compared the prediction with their notes after finishing.",
    "The diary design leaves room for self-selection. Motivated readers may have been more likely to return in the first place.",
    "Twelve readers completed all three short sessions and nine reported an easier start by Friday.",
    "Schedule a short revisit two days after finishing a paper.",
  ],
  [
    "A field guide to local indexes",
    "Index Journal",
    "Search",
    9,
    "Compare indexing costs",
    "A compact index can answer simple title queries on a laptop.",
    "The authors rebuilt a local index after adding each group of documents. They tracked memory, time and result quality separately.",
    "This benchmark covers titles and keywords. Full text and semantic retrieval require separate measurements.",
    "A ten-thousand-title index occupied just under eight megabytes.",
    "Measure title lookup before adding another service.",
  ],
];
const models = {
  ChatGPT: ["GPT-5.4", "GPT-5 mini"],
  Antigravity: ["Gemini 3 Pro", "Gemini 3 Flash"],
};
function initial() {
  let items = seed.map(
    ([title, by, topic, min, why, summary, detail, limit, quote, tip], id) => ({
      id,
      title,
      by,
      topic,
      min,
      why,
      summary,
      detail,
      limit,
      quote,
      tip,
      status: id === 5 ? "Too large" : "Ready",
      coverage: "Full article",
      contexts: [],
    }),
  );
  for (let topic of ["Learning", "Search"])
    items.push({
      id: items.length,
      title:
        topic === "Learning"
          ? "Remembering what you read"
          : "Finding the right passage",
      topic,
      by: "Knowledge page",
      page: true,
      status: "Ready",
      summary:
        topic === "Learning"
          ? "Recall exposes gaps. A second reading can then target the specific gaps you found. The studies disagree on what to optimize for, immediate accuracy or memory a week later."
          : "Start with a recognizable clue, then inspect a small set of matching passages. Broader context may help synthesis at the cost of slower retrieval. The best cutoff remains uncertain.",
    });
  return {
    items,
    provider: "ChatGPT",
    model: models.ChatGPT[0],
    connected: { ChatGPT: true },
    usage: { ChatGPT: 4, Antigravity: 0 },
    view: {
      filter: "Today",
      query: "",
      id: null,
      root: null,
      trail: [],
      tab: "Summary",
    },
    history: [],
  };
}
const names = { A: "Edition", B: "Desk", C: "Stream" },
  states = { A: initial(), B: initial(), C: initial() };
let variant =
    "ABC"
      .split("")
      .find((k) => k === new URLSearchParams(location.search).get("variant")) ||
    "A",
  s = states[variant];
const item = (id) => s.items[id],
  btn = (a, t, c = "") =>
    `<button type="button" class="${c}" data-act="${a}">${t}</button>`;
const paths = {
  search: "M17 17l5 5 M19 11a8 8 0 1 1-16 0 8 8 0 1 1 16 0",
  engine:
    "M3 7h5m5 0h8M3 17h10m5 0h3M13 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0",
  plus: "M12 4v16M4 12h16",
  book: "M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14",
  logo: "M12 1 22 7v10l-10 6-10-6V7L12 1v12L2 7m10 6 10-6M12 13v10",
};
const icon = (k) =>
  `<svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[k]}"/></svg>`;
// Original geometric landscapes, cut from successive layers of ink.
function printArt(id) {
  let [sky, sun, mid, ink] = [
    ["#f2cd96", "#ec6039", "#697f95", "#183953"],
    ["#c3d6c3", "#fff1bb", "#54978c", "#164e52"],
    ["#d3d4ec", "#fcfaf2", "#928cbf", "#393667"],
    ["#edbba2", "#fff2c2", "#c46a52", "#5b3040"],
  ][id % 4];
  let trees = "",
    lines = "";
  for (let i = 0; i < 60; i++) {
    let x = i * 6,
      h = (Math.cos(i * 13) * 13 + 26) * (1 + Math.cos(i / 11) * 0.7),
      y = 162 + 20 * Math.sin(i / 15);
    trees += `M${x} ${y - h}l-9 ${h + 5}h18Z`;
    lines += `M${(i * 37) % 310} ${148 + i * 1.1}h${(i * 7) % 40}`;
  }
  return `<svg class="art" viewBox="0 0 320 210" preserveAspectRatio="xMidYMid slice" aria-hidden="true"><path fill="${sky}" d="M0 0h320v210H0z"/><circle fill="${sun}" cx="${202 - (id % 3) * 40}" cy="69" r="44"/><path fill="${mid}" d="M0 94 52 50 98 99 128 80 198 127 280 60 320 101V210H0Z"/><path fill="${ink}" opacity=".6" d="M0 70Q95 90 170 140L320 90V210H0Z"/><path fill="${sky}" d="M0 143h320v67H0z"/><path stroke="${mid}" d="${lines}"/><path fill="${ink}" d="M0 160Q164 200 320 146v64H0Z${trees}"/><path stroke="${ink}" fill="none" stroke-width="2" d="M76 37q7 0 9 5 2-6 10-6m4-10q5 0 7 4 2-5 7-5"/></svg>`;
}

function busy(i) {
  return !["Ready", "Too large", "Sign-in required"].includes(i.status);
}
function matches(filter, query = s.view.query) {
  const q = query.trim().toLowerCase();
  return s.items
    .filter((i) =>
      q
        ? [
            i.title,
            i.by,
            i.topic,
            i.summary,
            i.detail,
            i.limit,
            i.quote,
            i.tip,
            i.url,
          ]
            .join(" ")
            .toLowerCase()
            .includes(q)
        : filter === "Today"
          ? i.id < 3
          : filter === "Library"
            ? !i.page
            : filter === "Pages"
              ? i.page
              : filter === "Working"
                ? busy(i)
                : !busy(i) && i.status !== "Ready",
    )
    .sort((a, b) => (a.id >= 8 || b.id >= 8 ? b.id - a.id : a.id - b.id));
}
function bar() {
  return `<header>${btn("home", icon("logo") + "Holocron", "brand")}<div class="grow"></div>${variant === "A" ? btn("search", icon("search") + "<span>Search</span>", "find") : ""}${btn("engine", icon("engine") + `Engine <small>${s.model}</small>`)}${btn("capture", icon("plus") + "Capture", "primary")}</header>`;
}
function filters() {
  return `<div class="filters">${["Today", "Library", "Pages", "Working", "Needs help"].map((f) => btn("filter:" + f, `${f} <small>${matchesWithoutQuery(f)}</small>`, !s.view.query && s.view.filter === f ? "on" : "")).join("")}</div>`;
}
function matchesWithoutQuery(f) {
  return matches(f, "").length;
}
function search() {
  return `<div class="search">${icon("search")}<input id="query" type="search" aria-label="Search library and pages" value="${esc(s.view.query)}" placeholder="${variant === "C" ? "Search or paste a link…" : "Search library and pages…"}">${s.view.query ? btn("clear", "Clear") : "<kbd>/</kbd>"}</div>`;
}
function row(i, index) {
  let label = i.page
    ? "Synthesis"
    : i.status === "Ready"
      ? `${i.min} min · ${i.coverage}`
      : i.status;
  return btn(
    "open:" + i.id,
    `${i.page ? icon("book") : printArt(i.id)}<span class="copy"><span class="meta">${esc(i.by)} · ${i.topic}</span><strong>${esc(i.title)}</strong><span class="why">${esc(i.status === "Too large" ? "Download exceeds 512 KB" : i.why || i.summary)}</span><span class="stamp ${i.status === "Ready" ? "" : "warn"}">${esc(label)}${i.contexts?.length ? " · via post" : ""}</span></span><span class="arrow">${variant === "C" ? "＋" : "↗"}</span>`,
    `row ${s.view.id === i.id || (variant === "B" && s.view.id == null && index === 0) ? "active" : ""} ${index === 0 && s.view.filter === "Today" && !s.view.query ? "lead" : ""}`,
  );
}
function list() {
  let v = s.view,
    entries = matches(v.filter);
  if (variant === "C" && v.root != null && !entries.includes(item(v.root)))
    entries.unshift(item(v.root));
  return (
    entries
      .map(
        (i, n) =>
          `<section id="entry${i.id}">${variant === "C" && v.root === i.id ? reader(item(v.id)) : row(i, n)}</section>`,
      )
      .join("") ||
    `<p class="empty">${v.query ? "No results. Try a topic like “learning”." : v.filter === "Working" ? "Nothing processing. New captures appear here." : "All clear. No captures need help."} ${btn("filter:Library", "View library →")}</p>`
  );
}
function links(i) {
  let peers = s.items
    .filter(
      (j) =>
        j.id !== i.id &&
        j.topic === i.topic &&
        j.status === "Ready" &&
        (!i.page || j.id < 6),
    )
    .sort((a, b) => +b.page - +a.page);
  return `<h3>${i.page ? "Sources on this topic" : "Explore " + i.topic}</h3>${peers.map((j) => btn("related:" + j.id, `<span>${j.page ? "Knowledge page" : esc(j.by)}</span>${esc(j.title)} →`, "link")).join("")}`;
}
function reader(i) {
  let v = s.view;
  let trail = v.trail
    .map((id, n) => btn("crumb:" + n, esc(item(id).title) + " /"))
    .join("");
  let top = `<div class="trail">${btn("queue", variant === "C" ? "− Collapse" : `← ${v.query ? "Results" : v.filter}`)}${trail}</div>`;
  let body = "";
  if (i.status !== "Ready") {
    body = busy(i)
      ? `<progress></progress><p role="status">${i.status} · ${i.model || s.model}</p><p>Saved to Library. You can leave this page.</p>`
      : `<h3>${i.status === "Too large" ? "Download stopped at 512 KB" : "This post requires sign-in"}</h3>${i.status === "Too large" ? `<p>The page is 1.4 MB. Allow up to 2 MB for this attempt only. Analysis still covers at most 40,000 characters.</p>${btn("retry:" + i.id, "Allow 2 MB once & retry", "primary")}` : "Holocron cannot access the signed-in page."}${btn("paste:" + i.id, "Paste source text", "outline")}`;
  } else if (i.page) body = `<p class="intro">${i.summary}</p>${links(i)}`;
  else {
    let tab = v.tab;
    body = `<div class="tabs">${["Summary", "Detail", "Takeaways", "Original"].map((t) => btn("tab:" + t, t, t === tab ? "on" : "")).join("")}</div>
${tab === "Summary" ? `<p class="intro">${esc(i.summary)}</p>${btn("tab:Detail", "Read the explanation →", "outline")}` : tab === "Detail" ? `<h3>How it works</h3><p>${esc(i.detail)}</p><h3>Where it may fall short</h3><p>${esc(i.limit)}</p>` : tab === "Takeaways" ? `<h3>Suggested application</h3><p>${esc(i.tip)}</p><h3>Interpretation</h3><p>${esc(i.limit)}</p>` : `<p class="original">${esc(i.raw || [i.detail, i.quote, i.limit].join("\n\n"))}</p>`}
${tab !== "Original" ? `<aside><div class="meta">Source claim</div><p>${esc(i.claim || ["Readers who practiced recall remembered more after a week.", "Checking the diagram helped most readers fix a mistake.", "A topic or publisher was often the first clue.", "Longer prompts increased median latency.", "Nine readers found it easier to resume by Friday.", "The title index fit in eight megabytes."][i.id] || i.summary)}</p>${btn("cite:" + i.id, icon("book") + "Supporting passage · §" + (i.raw ? 1 : 2), "text")}</aside>` : ""}
${links(i)}`;
  }
  return `<article id="read">${top}<div class="meta">${esc(i.by)} · ${i.topic}</div><h1>${esc(i.title)}</h1>
<p class="sub">${i.page ? "Knowledge page · Cross-source synthesis" : `${i.status} · ${i.status === "Ready" ? i.coverage + " · " + i.min + " min" : i.coverage || "Awaiting download"} ${i.model ? " · " + i.model : ""}`}</p>
${i.id >= 8 && !i.raw ? '<p class="sub">Simulated example · URL not fetched</p>' : ""}${i.url ? `<small>${esc(i.url)}</small>` : ""}
${i.contexts?.length ? `<details><summary>Discovered via post</summary>${i.contexts.map((c) => `<p>${esc(c)}</p>`).join("")}</details>` : ""}
${i.sibling != null ? btn("related:" + i.sibling, "Paired source · " + esc(item(i.sibling).title) + " →", "text") : ""}
${i.note ? `<details><summary>Private note</summary>${esc(i.note)}</details>` : ""}${body}${btn("queue", "← Return to " + (v.query ? "results" : v.filter), "text")}</article>`;
}
function title() {
  let v = s.view;
  return v.query
    ? "Search results"
    : {
        Today: "Today’s reading",
        Library: "Source library",
        Pages: "Knowledge pages",
        Working: "In progress",
        "Needs help": "Needs help",
      }[v.filter];
}
function VariantA() {
  let v = s.view;
  return (
    bar() +
    `<main>${v.id != null ? reader(item(v.id)) : `${filters()}${v.search || v.query ? search() : ""}<div class="mast"><h1>${title()}</h1>${!v.query && v.filter === "Today" ? "<span>3 picks &nbsp; / &nbsp; 15 min</span>" : ""}</div><div id="rows">${list()}</div>`}</main>`
  );
}
function VariantB() {
  let v = s.view,
    i = item(v.id) ?? matches(v.filter)[0];
  let strip =
    v.id == null
      ? ""
      : `<nav id="strip" aria-label="Reading list">${btn("queue", "← " + (v.query ? "Results" : v.filter))}${matches(
          v.filter,
        )
          .map((j) =>
            btn("open:" + j.id, esc(j.title), j.id === v.id ? "on" : ""),
          )
          .join("")}</nav>`;
  return (
    bar() +
    `<main class="${v.id != null ? "reading" : ""}"><div id="rail">${search()}${filters()}<h2>${title()}</h2><div id="rows">${list()}</div></div><div id="pane">${strip}${i ? reader(i) : '<p class="empty">Select a source to read.</p>'}</div></main>`
  );
}
function VariantC() {
  return (
    bar() +
    `<main><div class="command"><h1>What’s on your mind?</h1>${search()}${filters()}</div><h2>${title()}</h2><div id="rows">${list()}</div></main>`
  );
}

function snapshot() {
  let v = s.view;
  v.scroll = scrollY;
  v.rail = $("#rail")?.scrollTop;
  v.pane = $("#pane")?.scrollTop;
  v.focus = document.activeElement?.dataset.act;
}
function draw() {
  let v = s.view;
  document.body.className = variant;
  app.innerHTML = v.engine
    ? bar() + engine()
    : { A: VariantA, B: VariantB, C: VariantC }[variant]();
  $("#switcher").innerHTML =
    btn("prev", "←") +
    btn("guide", `${variant} · ${names[variant]} <small>Study</small>`) +
    btn("next", "→");
  if ($("#rail")) $("#rail").scrollTop = v.rail || 0;
  if ($("#pane")) $("#pane").scrollTop = v.pane || 0;
  scrollTo(0, v.scroll || 0);
  if ($("#strip .on"))
    $("#strip").scrollLeft = $("#strip .on").offsetLeft - 115;
  if (v.focus && !modal.open)
    app
      .querySelector(`[data-act="${v.focus}"]`)
      ?.focus({ preventScroll: true });
}
function move(changes, replace = false) {
  snapshot();
  if (!replace) {
    s.history.push(structuredClone(s.view));
    history.pushState({ variant, index: s.history.length }, "", location.href);
  }
  Object.assign(s.view, { scroll: 0, pane: 0, focus: null, ...changes });
  draw();
}
function resetList(filter = "Today", query = "", search = false) {
  move({
    filter,
    query,
    search,
    id: null,
    root: null,
    trail: [],
    engine: false,
    rail: 0,
    tab: "Summary",
  });
}
function openItem(id, related = false) {
  let v = s.view,
    prev = v.id ?? matches(v.filter)[0]?.id;

  move({
    id,
    engine: false,
    root: related ? v.root : id,
    tab: "Summary",
    trail: related ? [...v.trail, prev] : [],
  });
  if (variant === "C") $("#read")?.scrollIntoView();
  $("#read button")?.focus({ preventScroll: true });
}
function switchTo(k) {
  snapshot();
  variant = k;
  s = states[k];
  history.replaceState(
    { variant, index: s.history.length },
    "",
    `?variant=${k}`,
  );
  draw();
  console.info(names[k], structuredClone(s));
}
onpopstate = (e) => {
  if (modal.open) modal.close();
  let { variant: k, index } = e.state || {};
  if (!states[k]) return;
  variant = k;
  s = states[k];
  if (s.history[index]) {
    s.view = s.history[index];
    s.history.length = index;
  }
  draw();
};
function show(heading, body) {
  modal.innerHTML = `<div class="between"><h2 id="heading">${heading}</h2>${btn("close", "Close ×")}</div>${body}`;
  if (!modal.open) modal.showModal();
  else modal.querySelector("button").focus();
  modal.scrollTop = 0;
}
function tick(state, i) {
  if (i.status === "Queued") i.status = "Downloading";
  else if (i.status === "Downloading") {
    if (i.url?.includes("linkedin.com/") && !i.raw)
      i.status = "Sign-in required";
    else if (i.url?.includes("oversize") && !i.approved && !i.raw)
      i.status = "Too large";
    else {
      i.status = "Analyzing";
      i.provider = state.provider;
      i.model = state.model;
    }
  } else if (i.status === "Analyzing") {
    i.status = "Ready";
    state.usage[i.provider]++;
    if (i.approved && !i.raw) i.coverage = "Partial · first 40,000 characters";
  }
  if (state === s) {
    snapshot();
    const active = document.activeElement,
      pos = active.selectionStart;
    const anchor = [...app.querySelectorAll("section")].find(
      (x) => x.getBoundingClientRect().bottom > 100,
    );
    const y = anchor?.getBoundingClientRect().top;
    let detailsOpen = [...app.querySelectorAll("details")].map((d) => d.open);
    if (!s.view.engine) {
      draw();
      app
        .querySelectorAll("details")
        .forEach((d, n) => (d.open = detailsOpen[n]));
    } else $("#usage").innerHTML = usage();
    if (anchor && $("#" + anchor.id) && !s.view.engine) {
      let offset = $("#" + anchor.id).getBoundingClientRect().top - y;
      if ($("#rail")) $("#rail").scrollTop += offset;
      else if (scrollY > 0) scrollBy(0, offset);
    }
    if (active.id === "query" && $("#query")) {
      $("#query").focus({ preventScroll: true });
      $("#query").setSelectionRange(pos, pos);
    }
    modal
      .querySelectorAll(`[data-status="${i.id}"]`)
      .forEach((el) => (el.textContent = i.status));
    $("#announce").textContent = i.title + " · " + i.status;
  }
  if (busy(i)) setTimeout(() => tick(state, i), 2300);
}
function run(i) {
  let state = s;
  i.status = "Queued";
  setTimeout(() => tick(state, i), 1500);
}
const examples = {
  Article: "https://journal.example/learning-by-teaching",
  Batch:
    "https://lab.example/attention\nhttps://lab.example/attention\nbroken link\nhttps://notes.example/recall",
  LinkedIn:
    "Maya Chen on LinkedIn: I tried teaching a concept to a colleague before reviewing my notes. It made my blind spots visible. Here’s the study: https://lab.example/teaching.",
};
function capture(value = "", recover = "") {
  show(
    recover !== "" ? "Replace with pasted text" : "Capture",
    `<div class="examples">${Object.keys(examples)
      .map((k) => btn("example:" + k, k))
      .join("")}</div>
<textarea autofocus id="input" rows="4" placeholder="Paste an article URL, one link per line, or source text">${esc(value)}</textarea>
<div id="preview" aria-live="polite"></div><details><summary>Private note · excluded from analysis</summary><textarea id="note" aria-label="Private note">${esc(item(recover)?.note)}</textarea></details>
<p class="sub">Simulation only · No links fetched or text sent.</p>`,
  );
  $("#input").dataset.recover = recover;
  preview();
  $("#input").focus();
}
function url(line) {
  try {
    let u = new URL(line);
    if (
      /^https?:$/.test(u.protocol) &&
      u.hostname.includes(".") &&
      !/\s/.test(line) &&
      !u.username &&
      !u.password
    ) {
      u.hash = "";
      return u.href;
    }
  } catch {}
}
function parse() {
  let raw = $("#input").value.trim(),
    lines = raw
      .split(/\n/)
      .map((x) => x.trim())
      .filter(Boolean);
  let links = [
    ...new Set(
      (raw.match(/https?:\/\/[^\s<>]+/g) || [])
        .map((x) => url(x.replace(/[.,;!?)\]”]+$/, "")))
        .filter(Boolean),
    ),
  ];
  let ref = links.find((x) => /linkedin\.com\/(posts|feed)|\/status\//.test(x));
  links = links.filter((x) => x !== ref);
  let seen = new Set(s.items.filter((i) => !i.raw).map((i) => i.url)),
    rows = lines.map((line) => {
      let key = url(line),
        status = !key ? "Invalid" : seen.has(key) ? "Duplicate" : "New";
      seen.add(key);
      return { line, key, status };
    });
  let mode = $("#input").dataset.mode;
  if (ref && links.length && lines.length > 1 && !mode) mode = "text";
  let likelyBatch =
    lines.length > 1 &&
    lines.filter((l) => url(l)).length >= lines.length / 2 &&
    !lines.some((l) => !url(l) && l.includes("://") && l.includes(" "));
  let text = mode
    ? mode === "text"
    : $("#input").dataset.recover !== "" ||
      (!likelyBatch &&
        lines.some(
          (l) =>
            !url(l) &&
            ((/\s/.test(l) && l.length > 15) ||
              links.some((x) => l.includes(x))),
        ));
  return { raw, links, rows, text, ref };
}
function preview() {
  let { raw, links, rows, text, ref } = parse(),
    p = $("#preview"),
    recover = $("#input").dataset.recover !== "";
  if (!raw) {
    p.innerHTML = "<p>One URL per line, or paste a post with its links.</p>";
    return;
  }
  if (raw.length > 40000) {
    p.innerHTML =
      '<p class="warn">Nothing saved. Shorten to 40,000 characters or split the submission.</p>';
    return;
  }
  let count = (k) => rows.filter((r) => r.status === k).length;
  p.innerHTML =
    (recover
      ? ""
      : btn(
          "mode:" + (text ? "links" : "text"),
          text ? "Treat as URL list" : "Use as source text",
          "text",
        )) +
    (text
      ? `<h3>What should be analyzed?</h3>
${
  links.length && !recover
    ? `<div class="choices">${["Article only", "Post only", "Both"].map((l, n) => `<label><input type="radio" name="scope" value="${n}">${l}</label>`).join("")}</div>
<label>Linked article<select id="dest">${links.map((l) => `<option>${esc(l)}</option>`).join("")}</select></label>`
    : ""
}
<div id="fields"><label>Coverage of pasted text<select id="coverage"><option>Excerpt</option><option>Full text</option><option>Abstract only</option></select></label>
<details><summary>Title, author & reference</summary><input id="title" placeholder="Source title"><input id="author" placeholder="Author or platform"><input id="ref" placeholder="Post permalink" value="${esc(ref)}"></details></div>
<p id="scopeInfo"></p><button id="submit" class="primary" data-act="save">Save & analyze</button>`
      : `<h3>${count("New")} new · ${count("Duplicate")} duplicate · ${count("Invalid")} invalid</h3>${rows.map((r, n) => `<div class="result"><b class="${r.key ? "" : "warn"}">${n + 1} · ${r.status}</b> ${esc(r.line)}</div>`).join("")}
${count("Invalid") ? '<p class="warn">Use one complete http or https URL per line. Invalid lines stay editable.</p>' : ""}
${rows.some((r) => r.key) ? btn("save", "Save valid links", "primary") : "<p>Nothing saved.</p>"}`);
  if (text) scopeInfo();
}
function scopeInfo() {
  let mode = $("#dest") ? $("input[name=scope]:checked")?.value : "1";
  $("#fields").hidden = mode === "0";
  $("#submit").disabled = !mode;
  $("#scopeInfo").textContent =
    {
      0: "Analyze the article. Keep the post as discovery context only.",
      1: "Analyze only the supplied text with the selected coverage. No links followed.",
      2: "Save two linked sources with separate evidence. Analyze the article and supplied text independently.",
    }[mode] || "Choose a scope before saving.";
}

function save() {
  let { raw, rows, text, links } = parse(),
    scope = $("#dest") ? $("input[name=scope]:checked")?.value : "1",
    recover = $("#input").dataset.recover;
  if (!raw || raw.length > 40000 || !scope) return;
  let results = [],
    errors = [],
    note = $("#note").value;
  function add(key, post = false) {
    let existing =
      recover !== ""
        ? item(recover)
        : s.items.find((i) => (post ? i.raw === raw : i.url === key && !i.raw));
    let i = existing || {
      ...s.items[0],
      id: s.items.length,
      contexts: [],
      sibling: null,
      note: "",
      url: null,
    };
    if (!existing || recover !== "") {
      let title = post
        ? $("#title").value || raw.slice(0, 65)
        : decodeURI_safe(new URL(key).pathname.slice(1).replaceAll("-", " ")) ||
          new URL(key).hostname;
      Object.assign(i, {
        title: title[0].toUpperCase() + title.slice(1),
        by: post ? $("#author").value || "Pasted text" : new URL(key).hostname,
        url: post ? $("#ref").value || existing?.url : key,
        coverage: post ? $("#coverage").value : "Full article",
        why: post ? "Supplied text" : "Sample analysis · simulated article",
        model: null,
      });
      if (post) {
        let first = raw.split(/(?<=[.!?])\s/)[0];
        Object.assign(i, {
          raw,
          summary: first,
          quote: first,
          detail: raw,
          limit:
            "This evidence only covers the supplied text. Linked sources require separate review.",
          tip: "Compare the author’s experience with a second source.",
          min: Math.ceil(raw.length / 1200),
          claim: first,
        });
      }
      if (!post && key.includes("learning-by-teaching"))
        Object.assign(i, {
          summary:
            "Explaining an idea to someone else helped readers notice gaps in their understanding.",
          detail:
            "Pairs took turns explaining the same passage. Listeners asked one question before the speaker revised their explanation.",
          limit:
            "The study measured the quality of the revision immediately after the conversation. Long-term recall was not tested.",
          quote:
            "Sixteen of twenty speakers identified a missing step after their partner asked a question.",
          claim: "Most speakers found a gap after a single question.",
          tip: "Ask a colleague to identify the least clear step in your explanation.",
        });
      if (!existing) s.items.push(i);
      run(i);
    }
    if (text && !post && !i.contexts.includes(raw)) i.contexts.push(raw);
    if (note && note !== i.note)
      i.note = [i.note, note].filter(Boolean).join("\n");
    results.push({
      i,
      duplicate: !!existing && recover === "",
      name: post ? i.title : key,
    });
    return i;
  }
  if (text) {
    let a = scope !== "1" && add($("#dest").value),
      b = scope !== "0" && add(null, true);
    if (a && b) {
      a.sibling = b.id;
      b.sibling = a.id;
    }
  } else rows.forEach((r) => (r.key ? add(r.key) : errors.push(r.line)));
  let d = results.filter((r) => r.duplicate).length;
  snapshot();
  draw();
  show(
    `${results.length - d} saved · ${d} duplicate · ${errors.length} invalid`,
    results
      .map(({ i, duplicate, name }) =>
        btn(
          "result:" + i.id,
          `<span>${esc(name)}</span>${duplicate ? "Already saved · " : ""}<b data-status="${i.id}">${i.status}</b> →`,
          "link",
        ),
      )
      .join("") +
      (errors.length
        ? `<p class="warn">Not saved · correct these lines only</p><textarea id="errors">${esc(errors.join("\n"))}</textarea>${btn("correct", "Review corrections", "outline")}`
        : "") +
      btn("library", "View library", "primary"),
  );
}
function decodeURI_safe(x) {
  try {
    return decodeURI(x);
  } catch {
    return x;
  }
}
function usage() {
  return `<h3>Today’s analysis usage</h3>${Object.entries(s.usage)
    .map(
      ([k, n]) =>
        `<div class="between"><b>${k}</b>${n} completed · ${k === "ChatGPT" ? n * 1250 + " tokens (reported)" : "tokens unavailable"}</div>`,
    )
    .join(
      "",
    )}<p>Remaining capacity unknown. Paid overages and automatic fallback are off.</p><h3>Processing · ${matchesWithoutQuery("Working")}</h3>${s.items
    .filter(busy)
    .map((i) => `<p>${esc(i.title)} · ${i.status}</p>`)
    .join("")}`;
}
function engine() {
  return `<main class="settings">${btn("back", "← Back", "text")}<h1>Engine</h1><p id="current">Active · ${s.provider} / ${s.model}</p>
<div class="box"><label>Analysis provider<select id="provider">${Object.keys(
    models,
  )
    .map((k) => `<option ${k === s.provider ? "selected" : ""}>${k}</option>`)
    .join("")}</select></label>
<div id="setup">${setup(s.provider)}</div></div><div id="usage">${usage()}</div><small>Simulated accounts, models and usage. No provider requests.</small></main>`;
}
function setup(p) {
  return !s.connected[p]
    ? `<p>Connect ${p} to discover models. This study simulates a signed-in local account.</p>${btn("connect", "Simulate sign-in", "outline")}`
    : `<p>● ${p} connected</p><label>Model<select id="model">${models[p].map((m) => `<option ${m === s.model ? "selected" : ""}>${m}</option>`).join("")}</select></label>
<label><input id="consent" type="checkbox" ${p === s.provider ? "checked" : ""}> Allow ${p} to analyze retained source text, excluding private notes.</label>
<p>Changes apply when the next analysis starts. Running jobs keep their model.</p>${btn("apply", "Save & enable", "primary")}<p role="status" id="notice"></p>`;
}
function guide() {
  show(
    "Reading study",
    `<p>Disposable simulation · reload to reset. Each design starts with its own copy.</p>${Object.entries(
      names,
    )
      .map(([k, n]) =>
        btn("switch:" + k, k + " · " + n, k === variant ? "on" : ""),
      )
      .join("")}
<h3>Try each without hints</h3><ol><li>Save a link, correct a mixed batch, then save both parts of a LinkedIn post. Watch one finish.</li><li>Recover the oversized field guide. What will be read?</li><li>Choose a useful read. Check its coverage, explanation, takeaways and original evidence.</li><li>Follow a knowledge page to a second source. Return to your starting place.</li><li>Find “latency”. Switch Engine providers and models. How much usage is known?</li></ol><p>Record success, first hesitation, extra steps, lost position, reading comfort and recovery confidence per design.</p><p>← → switch · / search · C capture · Esc back</p>`,
  );
}
function back() {
  if (s.history.length) history.back();
  else resetList();
}
document.addEventListener("click", (e) => {
  let a = e.target.closest("[data-act]")?.dataset.act;
  if (!a) return;
  let [action, arg] = a.split(":"),
    id = Number(arg),
    v = s.view;
  switch (action) {
    case "prev":
    case "next":
      switchTo(
        "ABC"[("ABC".indexOf(variant) + (action === "next" ? 1 : 2)) % 3],
      );
      break;
    case "guide":
      guide();
      break;
    case "switch":
      modal.close();
      switchTo(arg);
      break;
    case "close":
      modal.close();
      break;
    case "home":
      resetList();
      break;
    case "filter":
      resetList(arg);
      break;
    case "library":
      modal.close();
      resetList("Library");
      break;
    case "result":
      modal.close();
      resetList("Library");
      openItem(id);
      break;
    case "open":
      openItem(id);
      break;
    case "related":
      openItem(id, true);
      break;
    case "crumb":
      move({
        id,
        trail: v.trail.slice(0, v.trail.indexOf(id)),
        tab: "Summary",
      });
      if (variant === "C") $("#read").scrollIntoView();
      break;
    case "back":
      back();
      break;
    case "queue": {
      let origin = s.history.findLast(
        (h) =>
          h.id == null &&
          !h.engine &&
          h.filter === v.filter &&
          h.query === v.query,
      );
      if (origin && v.id != null) move({ ...origin, root: null });
      else resetList(v.filter, v.query, !!v.query);
      break;
    }
    case "tab": {
      snapshot();
      v.tab = arg;
      draw();
      break;
    }
    case "cite": {
      let i = item(id);
      show(
        "Original passage",
        `<p>${esc(i.by)} · ${i.coverage} · §${i.raw ? 1 : 2}</p><p>${esc(i.title)}</p><blockquote>${esc(i.quote)}</blockquote><p>${esc(i.raw ? i.raw.slice(i.quote.length) : i.limit)}</p>${btn("close", "Return to reading", "primary")}`,
      );
      break;
    }
    case "capture":
      capture();
      break;
    case "example":
      $("#input").value = examples[arg];
      delete $("#input").dataset.mode;
      preview();
      break;
    case "mode":
      $("#input").dataset.mode = arg;
      preview();
      break;
    case "save":
      save();
      break;
    case "correct":
      capture($("#errors").value);
      break;
    case "retry":
      if (variant === "B" && v.id == null) v.id = id;
      run(item(id));
      item(id).approved = true;
      snapshot();
      draw();
      break;
    case "paste":
      capture("", arg);
      break;
    case "engine":
      if (!v.engine) move({ engine: true });
      break;
    case "connect":
      s.connected[$("#provider").value] = true;
      $("#setup").innerHTML = setup($("#provider").value);
      break;
    case "apply":
      if (!$("#consent").checked) {
        $("#notice").textContent =
          "Confirm permission for this provider to continue.";
        break;
      }
      s.provider = $("#provider").value;
      s.model = $("#model").value;
      draw();
      $("#notice").textContent = "Enabled · " + s.model;
      break;
    case "search":
      resetList(v.filter, "", true);
      $("#query").focus();
      break;
    case "clear": {
      let origin = s.history.findLast(
        (h) => !h.query && !h.engine && h.filter === v.filter && h.id == null,
      );
      if (origin) move({ ...origin, search: true });
      else resetList(v.filter, "", true);
      break;
    }
  }
});
document.addEventListener("change", (e) => {
  if (e.target.name === "scope") scopeInfo();
  if (e.target.id === "provider") $("#setup").innerHTML = setup(e.target.value);
});
document.addEventListener("input", (e) => {
  if (e.target.id === "input") {
    let fields = ["title", "author", "ref", "coverage", "dest"].map((id) => [
      id,
      $("#" + id)?.value,
    ]);
    let scope = $("input[name=scope]:checked")?.value;
    preview();
    for (let [id, value] of fields)
      if (
        value &&
        $("#" + id) &&
        (id !== "dest" || parse().links.includes(value))
      )
        $("#" + id).value = value;
    if (scope && $("#dest")) {
      $('input[name=scope][value="' + scope + '"]').checked = true;
      scopeInfo();
    }
  }
  if (e.target.id === "query") {
    let q = e.target.value;

    let pos = e.target.selectionStart;
    if (!s.view.query && q) {
      snapshot();
      s.history.push(structuredClone(s.view));
      history.pushState(
        { variant, index: s.history.length },
        "",
        location.href,
      );
    }
    Object.assign(s.view, {
      query: q,
      id: null,
      root: null,
      trail: [],
      rail: 0,
      pane: 0,
      tab: "Summary",
    });
    draw();
    $("#query").focus();
    $("#query").setSelectionRange(pos, pos);
  }
});
document.addEventListener("paste", (e) => {
  if (e.target.id === "query" && variant === "C") {
    let x = e.clipboardData.getData("text");
    if (x.includes("\n") || x.includes("://")) {
      e.preventDefault();
      capture(x);
    }
  }
});
document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (
    e.target.id === "input" &&
    e.key === "Enter" &&
    !e.shiftKey &&
    !parse().text &&
    url(e.target.value.trim()) &&
    $("#input").dataset.recover === ""
  ) {
    e.preventDefault();
    save();
    return;
  }
  if (e.target.id === "query" && e.key === "Escape") {
    e.preventDefault();
    resetList(s.view.filter);
    return;
  }
  if (e.target.id === "query" && e.key === "Enter") {
    if (variant === "C" && url(e.target.value)) capture(e.target.value);
    else $("#rows button")?.click();
  }
  if (modal.open || e.target.matches("input,textarea,select,[contenteditable]"))
    return;
  if (e.key === "Escape") back();
  if (e.key === "ArrowLeft" || e.key === "ArrowRight")
    $(`[data-act=${e.key === "ArrowLeft" ? "prev" : "next"}]`).click();
  if (e.key === "c" || e.key === "/") {
    e.preventDefault();
    $(`[data-act=${e.key === "c" ? "capture" : "search"}]`)?.click();
    if (e.key === "/" && !$("#query")?.offsetWidth)
      resetList(s.view.filter, "", true);
    if (e.key === "/") $("#query").focus();
  }
});
history.scrollRestoration = "manual";
switchTo(variant);
