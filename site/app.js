/* FRC Power: a static site that reads the JSON written by pipeline/build.py. */
(() => {
  "use strict";

  const $main = document.getElementById("main");
  const NUM = new Intl.NumberFormat("en-US");
  const TABS = [["overview", "Overview"], ["stats", "Stats"], ["rivalries", "Rivalries"]];
  const MAX_RATING = 15000;
  const AVG_RATING = 7500;
  const SVGNS = "http://www.w3.org/2000/svg";

  const state = {
    meta: null, rows: [], active: [], regions: {}, byNum: new Map(),
    region: "all", shown: 25, statsMode: "recent",
    current: null, routeId: 0,
  };

  // ---------------------------------------------------------------- helpers

  function el(tag, props = {}, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (v == null || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat(Infinity)) {
      if (kid == null || kid === false) continue;
      n.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return n;
  }

  function svg(tag, props = {}, ...kids) {
    const n = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(props)) if (v != null) n.setAttribute(k, v);
    for (const kid of kids.flat(Infinity)) if (kid != null) n.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    return n;
  }

  async function getJSON(path) {
    const bundle = window.FRC_BUNDLE;
    if (bundle) {
      if (path in bundle) return bundle[path];
      const e = new Error("not in bundle");
      e.status = 404;
      throw e;
    }
    const res = await fetch(path);
    if (!res.ok) {
      const e = new Error("HTTP " + res.status);
      e.status = res.status;
      throw e;
    }
    return res.json();
  }

  const fmt = (n) => NUM.format(n);
  const record = (r) => (r ? `${r[0]}\u2013${r[1]}${r[2] ? "\u2013" + r[2] : ""}` : "");
  const plural = (n, one, many) => `${fmt(n)} ${n === 1 ? one : many}`;
  const teamName = (n) => (state.byNum.get(n) ? state.byNum.get(n).name : `Team ${n}`);

  function bumper(number, size, color) {
    return el("span", { class: `bumper ${size ? "s-" + size : ""} ${color || ""}`.trim(), text: String(number) });
  }

  /** Percent change versus the field average, with a glyph so colour is never the only cue. */
  function delta(x) {
    if (x == null || Number.isNaN(x)) return el("span", { class: "na", text: "No data" });
    const p = x * 100, a = Math.abs(p);
    const dir = a < 0.5 ? "flat" : p > 0 ? "up" : "down";
    const text = (a < 10 ? a.toFixed(1) : String(Math.round(a))) + "%";
    const glyph = dir === "up" ? "\u25B2" : dir === "down" ? "\u25BC" : "\u2013";
    const word = dir === "up" ? " above average" : dir === "down" ? " below average" : " about average";
    return el("span", { class: `delta ${dir}` }, el("i", { "aria-hidden": "true", text: glyph }), text, el("span", { class: "sr", text: word }));
  }

  function percent(x) {
    return x == null ? el("span", { class: "na", text: "No data" }) : `${Math.round(x * 100)}%`;
  }

  function meter(rating) {
    const w = Math.max(0, Math.min(1, rating / MAX_RATING)) * 100;
    return el("div", { class: "meter", "aria-hidden": "true" }, el("i", { style: `width:${w}%` }));
  }

  function regionName(code) {
    const r = state.regions[code];
    return r ? r.name : code;
  }

  function setTitle(t) { document.title = t ? `${t} \u2013 FRC Power` : "FRC Power"; }

  function toTop() {
    window.scrollTo(0, 0);
    $main.focus({ preventScroll: true });
  }

  // ---------------------------------------------------------------- start up

  async function init() {
    try {
      const [index, meta] = await Promise.all([getJSON("data/index.json"), getJSON("data/meta.json")]);
      state.meta = meta;
      state.regions = index.regions;
      state.rows = index.rows.map((r) => Object.fromEntries(index.fields.map((f, i) => [f, r[i]])));
      for (const r of state.rows) state.byNum.set(r.number, r);
      state.active = state.rows.filter((r) => r.active).sort((a, b) => a.rank - b.rank);
    } catch (err) {
      const local = location.protocol === "file:";
      $main.replaceChildren(el("div", { class: "empty" },
        el("h1", { text: "The team data didn't load" }),
        el("p", { text: local
          ? "Browsers block local files from loading data. In the site folder, run \u201Cpython -m http.server\u201D and open http://localhost:8000."
          : "Run pipeline/build.py to create site/data, then reload this page." })));
      return;
    }
    const when = new Date(state.meta.generated_at);
    const asof = document.getElementById("asof");
    const season = state.meta.season_complete ? `Data through the ${state.meta.latest_season} season` : `${state.meta.latest_season} season in progress`;
    asof.textContent = `${season}, updated ${when.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })}`;
    window.addEventListener("hashchange", route);
    route();
  }

  function route() {
    const id = ++state.routeId;
    const m = /^team-(\d{1,5})(?:-(overview|stats|rivalries))?$/.exec(location.hash.slice(1));
    if (m) showTeam(Number(m[1]), m[2] || "overview", id);
    else showHome();
  }

  // ---------------------------------------------------------------- home

  function search(q) {
    const s = q.toLowerCase();
    const digits = /^\d+$/.test(s);
    const tokens = s.split(/\s+/).filter(Boolean);
    const hits = [];
    for (const r of state.rows) {
      const num = String(r.number);
      let score = -1;
      if (digits) {
        if (num === s) score = 100;
        else if (num.startsWith(s)) score = 60;
      }
      if (score < 0) {
        const hay = `${r.name} ${r.location}`.toLowerCase();
        if (tokens.every((t) => hay.includes(t))) score = r.name.toLowerCase().startsWith(s) ? 50 : 20;
      }
      if (score >= 0) hits.push([score + (r.active ? 5 : 0), r]);
    }
    hits.sort((a, b) => b[0] - a[0] || b[1].rating - a[1].rating);
    return hits.slice(0, 20).map((h) => h[1]);
  }

  function showHome() {
    state.current = null;
    setTitle("");
    const lead = state.active[0];

    const input = el("input", {
      type: "text", inputmode: "search", autocomplete: "off", spellcheck: "false", autocapitalize: "off",
      placeholder: "Team number or name", "aria-label": "Search for a team by number or name",
    });
    const results = el("div", { "aria-live": "polite" });
    const finder = el("div", { class: "finder" }, input, results,
      lead ? el("p", { class: "hint" }, "Try ", el("a", { href: `#team-${lead.number}`, text: String(lead.number) }), ", the top-rated team, or type part of a name.") : null);
    const board = el("section", { "aria-labelledby": "board-h" });

    function links() { return [...results.querySelectorAll("a")]; }

    function renderResults() {
      const q = input.value.trim();
      board.hidden = q.length > 0;
      if (!q) { results.replaceChildren(); return; }
      const hits = search(q);
      if (!hits.length) {
        results.replaceChildren(el("p", { class: "empty", text: `No team matches \u201C${q}\u201D. Try a team number, or part of a name or city.` }));
        return;
      }
      results.replaceChildren(el("ul", { class: "results" }, hits.map((r) =>
        el("li", {},
          el("a", { href: `#team-${r.number}` },
            bumper(r.number, "md", r.active ? "" : "gray"),
            el("div", { class: "who" }, el("div", { class: "name", text: r.name }), el("div", { class: "where", text: r.location || regionName(r.region) })),
            el("div", { class: "score" }, fmt(r.rating), el("small", { text: r.active ? `Rank ${r.rank}` : "Inactive" })))))));
    }

    input.addEventListener("input", renderResults);
    input.addEventListener("focus", () => finder.classList.add("typing"));
    input.addEventListener("blur", () => finder.classList.remove("typing"));
    input.addEventListener("keydown", (e) => {
      const first = links()[0];
      if (e.key === "Enter" && first) { e.preventDefault(); first.click(); }
      else if (e.key === "ArrowDown" && first) { e.preventDefault(); first.focus(); }
      else if (e.key === "Escape") { input.value = ""; renderResults(); }
    });
    results.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
      const list = links();
      const i = list.indexOf(document.activeElement);
      if (i < 0) return;
      e.preventDefault();
      if (e.key === "ArrowDown") (list[i + 1] || list[i]).focus();
      else (i === 0 ? input : list[i - 1]).focus();
    });

    $main.replaceChildren(
      el("section", { class: "hero" },
        el("h1", { text: "Look up any FRC team" }),
        el("p", { class: "lede", text: `Ratings, stats and rivals for ${fmt(state.meta.teams)} teams that have played official matches since ${state.meta.first_season}.` }),
        finder),
      board,
      el("details", { class: "how" },
        el("summary", { text: "How the rating works" }),
        el("p", { text: "Every team starts at 7,500. Win a match and your rating goes up; beat a stronger alliance, or win by a lot, and it goes up more. Lose and it goes down by the same logic. Alliances are judged by the average rating of their three teams. Each offseason, ratings drift a quarter of the way back toward 7,500, because the game and the robots change every year. The scale is nominally 0 to 15,000, but it has no hard limits." })));

    renderBoard(board);
    toTop();
  }

  function renderBoard(board) {
    const regionCodes = Object.entries(state.regions).filter(([, r]) => r.active > 0).sort((a, b) => b[1].active - a[1].active || a[1].name.localeCompare(b[1].name));
    const select = el("select", { id: "region", onchange: (e) => { state.region = e.target.value; state.shown = 25; renderBoard(board); } },
      el("option", { value: "all", text: "All regions" }),
      regionCodes.map(([code, r]) => el("option", { value: code, text: `${r.name} (${r.active})` })));
    select.value = regionCodes.some(([c]) => c === state.region) ? state.region : "all";
    state.region = select.value;

    const list = state.region === "all" ? state.active : state.active.filter((r) => r.region === state.region);
    const body = list.slice(0, state.shown).map((r, i) =>
      el("tr", {},
        el("td", { class: "rank", text: String(i + 1) }),
        el("td", {}, el("div", { class: "team" }, bumper(r.number, "sm"), el("a", { href: `#team-${r.number}`, text: r.name }))),
        el("td", { class: "region", text: regionName(r.region) }),
        el("td", { class: "rating num" }, el("b", { text: fmt(r.rating) }), meter(r.rating))));

    board.replaceChildren(
      el("div", { class: "board-head" },
        el("h2", { id: "board-h", text: state.region === "all" ? "Top teams right now" : `Top teams in ${regionName(state.region)}` }),
        el("label", {}, "Region", select)),
      el("div", { class: "table-wrap" },
        el("table", { class: "board" },
          el("thead", {}, el("tr", {},
            el("th", { scope: "col", text: "#" }), el("th", { scope: "col", text: "Team" }),
            el("th", { scope: "col", class: "region", text: "Region" }), el("th", { scope: "col", class: "num", text: "Rating" }))),
          el("tbody", {}, body))),
      list.length > state.shown
        ? el("p", { class: "more" }, el("button", { class: "btn", type: "button", text: `Show 25 more (${fmt(list.length - state.shown)} left)`,
            onclick: () => { state.shown += 25; renderBoard(board); } }))
        : null);
  }

  // ---------------------------------------------------------------- team page

  async function showTeam(num, tab, id) {
    if (state.current && state.current.num === num) { setTab(tab); return; }
    state.current = null;
    $main.replaceChildren(el("p", { class: "loading", text: `Loading team ${num}\u2026` }));
    let doc;
    try {
      doc = await getJSON(`data/teams/${num}.json`);
    } catch (err) {
      if (id !== state.routeId) return;
      setTitle(`Team ${num}`);
      $main.replaceChildren(el("div", { class: "empty" },
        el("h1", { text: `No data for team ${num}` }),
        el("p", { text: err.status === 404 ? "A team shows up here once it has played an official match in the data, which starts in " + state.meta.first_season + "." : "The team file didn't load. Reload the page to try again." }),
        el("p", {}, el("a", { href: "#home", text: "Back to search" }))));
      return;
    }
    if (id !== state.routeId) return;

    state.current = { num, doc, panels: {}, tab: null };
    const place = [doc.city, doc.state, doc.country].filter(Boolean).join(", ");
    const chips = [
      doc.active ? el("span", { class: "chip on", text: "Active" }) : el("span", { class: "chip", text: `Inactive, last played ${doc.last_season}` }),
      el("span", { class: "chip", text: doc.region.name }),
      doc.rookie_year ? el("span", { class: "chip", text: `Rookie season ${doc.rookie_year}` }) : null,
      doc.rating.rank ? el("span", { class: "chip", text: `Rank ${doc.rating.rank} of ${fmt(doc.rating.of)}` }) : null,
    ];
    const avatar = doc.avatar && /^[A-Za-z0-9+/=]+$/.test(doc.avatar)
      ? el("img", { class: "avatar", src: `data:image/png;base64,${doc.avatar}`, alt: `${doc.nickname} icon`, width: "64", height: "64" })
      : null;

    const tablist = el("div", { class: "tabs", role: "tablist", "aria-label": "Team sections" },
      TABS.map(([key, label]) => el("button", {
        type: "button", role: "tab", id: `tab-${key}`, "aria-controls": "panel", "aria-selected": "false", tabindex: "-1",
        text: label,
        onclick: () => { location.hash = key === "overview" ? `#team-${num}` : `#team-${num}-${key}`; },
        onkeydown: (e) => tabKeys(e, num),
      })));
    const panel = el("div", { class: "panel", id: "panel", role: "tabpanel", tabindex: "0" });
    state.current.panel = panel;
    state.current.tablist = tablist;

    $main.replaceChildren(
      el("p", { class: "crumb" }, el("a", { href: "#home", text: "All teams" })),
      el("header", { class: "team-head" },
        avatar,
        bumper(num, "xl", doc.active ? "" : "gray"),
        el("div", {}, el("h1", { text: doc.nickname }), el("p", { class: "sub", text: place || "Location not listed" }), el("div", { class: "chips" }, chips))),
      tablist, panel);
    setTab(tab);
    toTop();
  }

  function tabKeys(e, num) {
    const keys = TABS.map((t) => t[0]);
    const cur = keys.findIndex((k) => `tab-${k}` === e.currentTarget.id);
    let next = null;
    if (e.key === "ArrowRight") next = (cur + 1) % keys.length;
    else if (e.key === "ArrowLeft") next = (cur + keys.length - 1) % keys.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = keys.length - 1;
    if (next == null) return;
    e.preventDefault();
    const target = document.getElementById(`tab-${keys[next]}`);
    target.focus();
    target.click();
  }

  function setTab(tab) {
    const cur = state.current;
    if (!cur) return;
    cur.tab = tab;
    for (const [key] of TABS) {
      const b = document.getElementById(`tab-${key}`);
      b.setAttribute("aria-selected", String(key === tab));
      b.tabIndex = key === tab ? 0 : -1;
    }
    cur.panel.setAttribute("aria-labelledby", `tab-${tab}`);
    const label = TABS.find((t) => t[0] === tab)[1];
    setTitle(`${cur.doc.nickname} ${cur.num}${tab === "overview" ? "" : ", " + label.toLowerCase()}`);
    renderPanel();
  }

  function renderPanel() {
    const cur = state.current;
    const build = { overview: overviewPanel, stats: statsPanel, rivalries: rivalriesPanel }[cur.tab];
    cur.panel.replaceChildren(build(cur.doc));
  }

  // ---- overview

  function gauge(value, width) {
    const W = width, H = 118, y0 = 44, th = 34;
    const x = (v) => Math.max(0, Math.min(1, v / MAX_RATING)) * W;
    const g = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "gauge", role: "img",
      "aria-label": `Rating ${fmt(value)} on a scale from 0 to ${fmt(MAX_RATING)}. The average is ${fmt(AVG_RATING)}.` });
    g.append(svg("rect", { x: 0, y: y0, width: W, height: th, fill: "#F2C230" }));
    for (let v = 0; v <= MAX_RATING; v += 250) {
      const len = v % 2500 === 0 ? th : v % 1000 === 0 ? 22 : v % 500 === 0 ? 15 : 9;
      const px = Math.min(W - 1, Math.max(1, x(v)));
      g.append(svg("line", { x1: px, x2: px, y1: y0, y2: y0 + len, stroke: "var(--tape)", "stroke-width": v % 2500 === 0 ? 2.5 : 1.3 }));
    }
    const labelStep = W < 500 ? 5000 : 2500;
    for (let v = 0; v <= MAX_RATING; v += labelStep) {
      const anchor = v === 0 ? "start" : v === MAX_RATING ? "end" : "middle";
      g.append(svg("text", { x: x(v), y: y0 + th + 20, "text-anchor": anchor, "font-size": 14, "font-weight": 600, fill: "var(--ink)", "font-family": "Barlow, sans-serif" }, fmt(v)));
    }
    g.append(svg("text", { x: x(AVG_RATING), y: y0 + th + 36, "text-anchor": "middle", "font-size": 12, fill: "#566274", "font-family": "Barlow, sans-serif" }, "average"));

    const px = x(value);
    const edge = px < 44 ? "start" : px > W - 44 ? "end" : "middle";
    const marker = svg("g", { class: "marker" },
      svg("polygon", { points: "-10,-16 10,-16 0,2", fill: "var(--tape)", transform: `translate(0 ${y0})` }),
      svg("text", { x: edge === "start" ? -10 : edge === "end" ? 10 : 0, y: y0 - 24, "text-anchor": edge, "font-size": 24, "font-weight": 800, fill: "var(--ink)", "font-family": "'Barlow Condensed', sans-serif" }, fmt(value)));
    marker.style.transform = `translateX(${x(AVG_RATING)}px)`;
    g.append(marker);
    requestAnimationFrame(() => requestAnimationFrame(() => { marker.style.transform = `translateX(${px}px)`; }));
    return g;
  }

  function historyChart(history, width) {
    const W = width, H = 270, m = { l: 58, r: 28, t: 24, b: 36 };
    const years = history.map((h) => h[0]), vals = history.map((h) => h[1]);
    const lo = Math.min(AVG_RATING, ...vals) - 700, hi = Math.max(AVG_RATING, ...vals) + 700;
    const y0 = Math.min(...years), y1 = Math.max(...years);
    const X = (yr) => (y1 === y0 ? (m.l + W - m.r) / 2 : m.l + ((yr - y0) / (y1 - y0)) * (W - m.l - m.r));
    const Y = (v) => m.t + (1 - (v - lo) / (hi - lo)) * (H - m.t - m.b);
    const chart = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img",
      "aria-label": `Rating at the end of each season: ${history.map((h) => `${h[0]} ${fmt(h[1])}`).join(", ")}.` });
    const step = hi - lo > 8000 ? 2000 : 1000;
    for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) {
      chart.append(svg("line", { x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v), stroke: "#C2C9D1", "stroke-width": 1 }));
      chart.append(svg("text", { x: m.l - 8, y: Y(v) + 4, "text-anchor": "end" }, fmt(v)));
    }
    chart.append(svg("line", { x1: m.l, x2: W - m.r, y1: Y(AVG_RATING), y2: Y(AVG_RATING), stroke: "#0E1A2B", "stroke-width": 1.5, "stroke-dasharray": "6 5" }));
    chart.append(svg("text", { x: W - m.r, y: Y(AVG_RATING) - 6, "text-anchor": "end", fill: "#0E1A2B" }, "average 7,500"));
    chart.append(svg("polyline", { points: history.map((h) => `${X(h[0])},${Y(h[1])}`).join(" "), fill: "none", stroke: "#1F5FD1", "stroke-width": 3.5, "stroke-linejoin": "round" }));
    const every = Math.max(history.length > 14 ? 2 : 1, Math.ceil(history.length / Math.max(2, Math.floor((W - m.l - m.r) / 52))));
    const labelPoints = history.length <= 14 && W >= 520;
    history.forEach(([yr, v], i) => {
      chart.append(svg("circle", { cx: X(yr), cy: Y(v), r: 5, fill: "#1F5FD1", stroke: "#F2F4F5", "stroke-width": 2 }));
      if (i % every === 0 || i === history.length - 1) {
        chart.append(svg("text", { x: X(yr), y: H - 12, "text-anchor": "middle" }, String(yr)));
        if (labelPoints) {
          const near = X(yr) < m.l + 24 ? "start" : X(yr) > W - m.r - 24 ? "end" : "middle";
          chart.append(svg("text", { x: X(yr) + (near === "start" ? -4 : near === "end" ? 4 : 0), y: Y(v) - 12, "text-anchor": near, fill: "#0E1A2B", "font-weight": 600 }, fmt(v)));
        }
      }
    });
    return chart;
  }

  function overviewPanel(doc) {
    const r = doc.rating;
    const avail = state.current && state.current.panel ? state.current.panel.clientWidth : 720;
    const half = window.innerWidth > 760 ? avail * 0.58 : avail;
    const gaugeW = Math.round(Math.max(300, Math.min(720, half)));
    const chartW = Math.round(Math.max(300, Math.min(1000, avail)));
    const season = state.meta.latest_season;
    const facts = [];
    if (r.rank) {
      facts.push(["Rank", el("span", {}, `${fmt(r.rank)} of ${fmt(r.of)}`, el("small", { text: `Better than ${r.percentile}% of active teams` }))]);
      facts.push([`In ${doc.region.name}`, `${fmt(r.region_rank)} of ${fmt(r.region_of)}`]);
    } else {
      facts.push(["Rank", el("span", {}, "Not ranked", el("small", { text: "Rankings cover teams that played in the latest season." }))]);
    }
    facts.push(["Season peak", `${fmt(r.peak)} in ${r.peak_year}`]);

    const about = [
      ["Location", [doc.city, doc.state, doc.country].filter(Boolean).join(", ") || "Not listed"],
      ["Region", `${doc.region.name}${doc.region.type === "district" ? " district" : ""}`],
      ["Rookie season", doc.rookie_year
        ? el("span", {}, String(doc.rookie_year), el("small", { text: "TBA records the rookie season, not an exact founding date." }))
        : "Not listed"],
      ["Status", doc.active ? `Active in ${season}` : `Last played in ${doc.last_season}`],
      ["In this data", doc.first_season === doc.last_season ? String(doc.first_season) : `${doc.first_season} to ${doc.last_season}`],
    ];
    if (doc.name && doc.name !== doc.nickname) about.push(["Full name", el("span", { style: "font-weight:400" }, doc.name)]);
    if (doc.website) {
      try {
        const u = new URL(doc.website);
        if (u.protocol === "http:" || u.protocol === "https:") about.push(["Website", el("a", { href: u.href, rel: "noopener noreferrer", text: u.host })]);
      } catch (_) { /* ignore a malformed website */ }
    }
    const dl = (rows) => el("dl", { class: "facts" }, rows.map(([k, v]) => [el("dt", { text: k }), el("dd", {}, v)]));

    return el("div", { class: "overview" },
      el("section", { "aria-label": "Rating" },
        el("h2", { text: "Rating" }),
        el("p", { class: "big", text: fmt(r.value) }),
        el("p", { class: "big-cap", text: doc.active ? "Where this team stands now. A new team starts at 7,500." : "This team's rating has been drifting back toward 7,500 since it stopped playing." }),
        gauge(r.value, gaugeW),
        dl(facts)),
      el("section", { "aria-label": "About" }, el("h2", { text: "About the team" }), dl(about)),
      el("section", { class: "wide" },
        el("h2", { text: "Rating by season" }),
        historyChart(r.history, chartW),
        el("p", { class: "note", text: "Each point is the rating at the end of a season. Ratings are pulled back toward 7,500 each offseason, so a team has to keep winning to stay up." })));
  }

  // ---- stats

  const EXPLAIN = {
    opr: "How many points the team adds to its alliance's score, compared with the average team that season. +40% means it adds about 40% more than the average team does.",
    score: "How the scores of this team's alliances compare with the average alliance score that season. It also reflects the partners the team played with, so it is rougher than OPR.",
    win: "Share of matches won, counting ties as half. Surrogate and disqualified matches are left out.",
    record: "Wins, losses and ties in official matches.",
  };

  function metric(title, value, compare, mean) {
    return el("div", { class: "metric" },
      el("h3", { text: title }),
      el("div", { class: "val" }, value),
      compare ? el("p", { class: "cmp" }, compare) : null,
      el("p", { class: "mean", text: mean }));
  }

  function statsPanel(doc) {
    const s = doc.stats;
    const mode = state.statsMode;
    const cur = s[mode === "recent" ? "recent" : "all_time"];
    const other = s[mode === "recent" ? "all_time" : "recent"];
    const otherLabel = mode === "recent" ? "All time" : "Recent";
    const m = state.meta;
    const note = mode === "recent"
      ? `Recent covers the ${m.recent_from === m.latest_season ? m.latest_season : `${m.recent_from} and ${m.latest_season}`} season${m.recent_from === m.latest_season ? "" : "s"}.`
      : `All time covers every season since ${doc.first_season}. Older seasons count for less: each four seasons back is worth half as much.`;

    const seg = el("div", { class: "seg", role: "group", "aria-label": "Time range" },
      [["recent", "Recent"], ["all", "All time"]].map(([key, label]) => el("button", {
        type: "button", text: label, "aria-pressed": String(mode === key),
        onclick: () => { state.statsMode = key; renderPanel(); },
      })));

    const body = cur
      ? el("div", { class: "metrics" },
          metric("OPR vs average", delta(cur.opr_pct), other ? el("span", {}, `${otherLabel} `, delta(other.opr_pct)) : null, EXPLAIN.opr),
          metric("Score vs average", delta(cur.score_pct), other ? el("span", {}, `${otherLabel} `, delta(other.score_pct)) : null, EXPLAIN.score),
          metric("Win rate", percent(cur.win_rate), other ? el("span", {}, `${otherLabel} `, percent(other.win_rate)) : null, EXPLAIN.win),
          metric("Record", record(cur.record), `${plural(cur.matches, "match", "matches")} in ${plural(cur.seasons, "season", "seasons")}`, EXPLAIN.record))
      : el("p", { class: "empty", text: mode === "recent" ? "This team has no matches in the recent seasons. Switch to All time to see its history." : "No stats yet." });

    const seasons = s.seasons.length
      ? el("section", {},
          el("h2", { text: "Season by season" }),
          el("div", { class: "table-wrap" }, el("table", {},
            el("thead", {}, el("tr", {}, ["Season", "Events", "Qual matches", "Record", "OPR", "OPR vs average", "Score vs average", "Rating at end"].map((h, i) => el("th", { scope: "col", class: i >= 4 ? "num" : "", text: h })))),
            el("tbody", {}, s.seasons.map((r) => el("tr", {},
              el("td", { text: String(r.year) }), el("td", { text: String(r.events) }), el("td", { text: String(r.matches) }),
              el("td", { text: record(r.record) }),
              el("td", { class: "num", text: r.opr == null ? "\u2013" : r.opr.toFixed(1) }),
              el("td", { class: "num" }, delta(r.opr_pct)), el("td", { class: "num" }, delta(r.score_pct)),
              el("td", { class: "num", text: fmt(r.rating) })))))),
          el("p", { class: "note", text: "OPR is in points and is not comparable between seasons, because every game scores differently. The percentages are, since each is measured against that season's average." }))
      : null;

    const events = s.events.length
      ? el("section", {},
          el("h2", { text: "Recent events" }),
          el("div", { class: "table-wrap" }, el("table", {},
            el("thead", {}, el("tr", {}, ["Event", "Season", "Qual matches", "OPR", "OPR vs average"].map((h, i) => el("th", { scope: "col", class: i >= 3 ? "num" : "", text: h })))),
            el("tbody", {}, s.events.map((e) => el("tr", {},
              el("td", { text: e.name }), el("td", { text: String(e.year) }), el("td", { text: String(e.quals) }),
              el("td", { class: "num", text: e.opr == null ? "\u2013" : e.opr.toFixed(1) }),
              el("td", { class: "num" }, delta(e.opr_pct))))))))
      : null;

    return el("div", {},
      el("section", {}, seg, el("p", { class: "seg-note", text: note }), body),
      seasons, events,
      el("details", { class: "how" },
        el("summary", { text: "How these numbers work" }),
        el("dl", {},
          el("dt", { text: "OPR" }), el("dd", { text: "Offensive power rating. For each event, we solve for the point contribution of every team that best explains all the qualification scores. A light correction pulls early-event numbers toward the event average." }),
          el("dt", { text: "Versus average" }), el("dd", { text: "Each season's average OPR (or alliance score) is the yardstick. Recent and all-time figures are averaged over the team's qualification matches." }),
          el("dt", { text: "Win rate" }), el("dd", { text: "Includes qualification and playoff matches. Ties count as half a win." }))));
  }

  // ---- rivalries

  function rivalrySection(title, blurb, entries, color, emptyText) {
    const list = entries.length
      ? el("ul", { class: "rlist" }, entries.map(([n, faced, w, l, t]) => el("li", {},
          bumper(n, "", color),
          el("a", { class: "nm", href: `#team-${n}`, text: teamName(n) }),
          el("div", { class: "rec" }, el("b", { text: record([w, l, t]) }), el("span", { text: plural(faced, "match", "matches") })))))
      : el("p", { class: "empty", text: emptyText });
    return el("section", {}, el("h2", { text: title }), el("p", { class: "blurb", text: blurb }), list);
  }

  function rivalriesPanel(doc) {
    const rv = doc.rivalries;
    const few = "Not enough matches yet. An opponent has to be faced at least 3 times to appear.";
    return el("div", { class: "rivals" },
      rivalrySection("Faced most", "Opponents this team has met in the most matches. Records are this team's wins, losses and ties.", rv.most_faced, "red", "No matches yet."),
      rivalrySection("Beaten most", "Opponents this team has beaten the most times, with at least 3 meetings.", rv.most_beaten, "red", few),
      rivalrySection("Lost to most", "Opponents that have beaten this team the most times, with at least 3 meetings.", rv.most_lost_to, "red", few),
      rivalrySection("Played with most", "Partners on the same alliance. Records are the alliance's results together.", rv.most_played_with, "", "No matches yet."));
  }

  init();
})();
