"""성도(atlas.js) 런타임 하네스 원문 — DOM/Canvas 스텁 위에서 실제 뷰어를 돌려 동작을 JSON으로 보고한다.

sdist에 함께 실리도록 .py 모듈 안에 문자열로 둔다(MANIFEST: tests/*.py). 테스트가 임시 폴더에 .js로 써서 node로 실행한다.
"""

HARNESS_JS = r"""// Arodam Atlas 런타임 하네스: DOM/Canvas 스텁 위에서 실제 atlas.js를 돌려 동작을 JSON으로 보고한다.
// 사용: node atlas_runtime_harness.js <atlas.js> <i18n.json>
"use strict";
const fs = require("fs");
const js = fs.readFileSync(process.argv[2], "utf8");
const i18n = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));

// --- 도메인 중립 합성 그래프: 140개 하위 목차 · 2단 목차 · 기억 링 · 트리거 ----------
const nodes = [], edges = [];
function add(n) { nodes.push(n); return nodes.length - 1; }
for (let i = 0; i < 2; i++) add({ id: "const:c" + i, kind: "constitution", title: "Core " + i, path: "c" + i + ".md", source_root: "constitution" });
const mem = [];
for (let i = 0; i < 60; i++) mem.push(add({ id: "kb:m" + i, kind: "memory", title: "Note " + i, path: "KB/m" + i + ".md", scope: "s" + (i % 3), source_root: "KB", folder_path: "KB/01" }));
for (let i = 0; i < 90; i++) edges.push([mem[(i * 7) % 60], mem[(i * 11 + 3) % 60], "wikilink"]);
// 실제 build_graph처럼 주 헌법 → 보조 헌법 · canonical_ref 기억 연결
edges.push([0, 1, "constitution"]); edges.push([0, mem[0], "constitution"]); edges.push([0, mem[1], "constitution"]);
function man(title, folder, extra) {
  return add(Object.assign({ id: "doc:" + folder + "/" + title, kind: "manual", title, path: folder + "/" + title + ".md",
    source_root: folder.split("/")[0], folder_path: folder, version_role: "current", pair_key: "" }, extra || {}));
}
const big = man("00_INDEX_big", "DocsA");
for (let i = 0; i < 140; i++) {
  const c = man("doc_" + i, "DocsA/sub" + (i % 4), { pair_key: "k" + Math.floor(i / 2), version_role: i % 2 ? "prior_ref" : "current" });
  edges.push([big, c, "toc"]);
}
const top = man("00_INDEX_two", "DocsB");
for (let s = 0; s < 4; s++) {
  const sh = man("00_toc_" + s, "DocsB/s" + s);
  edges.push([top, sh, "toc"]);
  for (let i = 0; i < 12; i++) edges.push([sh, man("t_" + s + "_" + i, "DocsB/s" + s), "toc"]);
}
for (let i = 0; i < 5; i++) { const t = add({ id: "route:R" + i, kind: "trigger", title: "Trigger " + i, path: "r#" + i, source_root: "routing" }); edges.push([t, mem[i * 5], "trigger"]); }
// 연결된 로컬 폴더(@local/<별칭>, 읽기 전용) — 일부러 가나다 역순으로 넣어 범례 정렬을 확인한다
for (const alias of ["TOOLS", "RULES", "Alpha_Docs"]) {
  const sr = "@local/" + alias;
  const lh = man("00_INDEX_" + alias, sr, { source_root: sr });
  edges.push([lh, man("guide_" + alias, sr, { source_root: sr }), "toc"]);
}
const data = { meta: { version: "0.0.0", scopes: [{ id: "s0", label: "s0", color: "#38bdf8" }, { id: "s1", label: "s1", color: "#34d399" }, { id: "s2", label: "s2", color: "#a78bfa" }],
  source_roots: ["constitution", "KB", "DocsA", "DocsB", "@local/TOOLS", "@local/RULES", "@local/Alpha_Docs", "routing"],
  kb_root: "KB", lang_default: "en" }, nodes, edges, i18n };

// --- DOM · Canvas 스텁 ----------------------------------------------------------
const arcs = []; const texts = []; let recording = false; let frame = 0;
const ctx = new Proxy({}, {
  get(tg, k) {
    if (k in tg) { return tg[k]; }
    if (k === "measureText") { return (s) => ({ width: String(s).length * 6 }); }
    if (k === "fillText") { return (s) => { if (recording) { texts.push(String(s)); } }; }
    if (k === "createRadialGradient") { return () => ({ addColorStop() {} }); }
    if (k === "arc") { return (x, y, r) => { if (recording && r < 40) { arcs.push([x, y, r]); } }; }
    return () => {};
  },
  set(tg, k, v) { tg[k] = v; return true; }
});
function mkEl(id) {
  const ls = {};
  return {
    id, style: {}, className: "", textContent: "", value: "", disabled: false,
    offsetWidth: id === "legend" ? 220 : (id === "panel" ? 390 : 0), offsetHeight: 50,
    classList: { _s: new Set(id === "help" ? ["hidden"] : []), add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); },
      toggle(c, f) { if (f === undefined ? !this._s.has(c) : f) { this._s.add(c); } else { this._s.delete(c); } }, contains(c) { return this._s.has(c); } },
    children: [], get firstChild() { return this.children[0] || null; },
    appendChild(c) { this.children.push(c); return c; }, removeChild(c) { this.children.splice(this.children.indexOf(c), 1); },
    attrs: {}, setAttribute(a, v) { this.attrs[a] = String(v); },
    getAttribute(a) { return Object.prototype.hasOwnProperty.call(this.attrs, a) ? this.attrs[a] : (a === "data-theme" ? "dark" : null); },
    addEventListener(t, f) { (ls[t] = ls[t] || []).push(f); }, fire(t, ev) { (ls[t] || []).forEach((f) => f(ev)); },
    getContext() { return ctx; }, select() {}
  };
}
const els = {};
function byId(id) { return els[id] || (els[id] = mkEl(id)); }
byId("arodam-data").textContent = JSON.stringify(data);
const winLs = {};
global.window = {
  innerWidth: 1600, innerHeight: 900, devicePixelRatio: 1,
  addEventListener(t, f) { (winLs[t] = winLs[t] || []).push(f); },
  localStorage: { _d: {}, getItem(k) { return this._d[k] || null; }, setItem(k, v) { this._d[k] = v; }, removeItem(k) { delete this._d[k]; } },
  requestAnimationFrame(f) { global.__raf = f; }, setTimeout() { return 1; }, clearTimeout() {}, setInterval() {},
  performance: { now: () => frame * 1000 }
};
Object.defineProperty(global, "navigator", { value: { language: "en-US" }, configurable: true });
// 화면 밖 별하늘 캔버스는 별도 컨텍스트로 받아 별(arc) 수를 센다
const starStats = { arcs: 0, gradients: 0, canvases: 0, pts: [], stops: [] };
const starCtx = new Proxy({}, {
  get(tg, k) {
    if (k in tg) { return tg[k]; }
    if (k === "createRadialGradient") { return () => { starStats.gradients++; return { addColorStop(o, c) { starStats.stops.push(c); } }; }; }
    if (k === "arc") { return (x, y) => { starStats.arcs++; starStats.pts.push([x, y]); }; }
    return () => {};
  },
  set(tg, k, v) { tg[k] = v; return true; }
});
function mkCanvas() { starStats.arcs = 0; starStats.pts = []; starStats.stops = []; starStats.canvases++; const c = mkEl("canvas"); c.getContext = () => starCtx; return c; }
// 별 분포 균일성: 4×4 격자 점유 칸 수 · x–y 피어슨 상관
function starUniformity(pts, w, h) {
  const cells = new Set();
  let sx = 0, sy = 0;
  pts.forEach(([x, y]) => { cells.add(Math.min(3, Math.floor((x / w) * 4)) + "," + Math.min(3, Math.floor((y / h) * 4))); sx += x; sy += y; });
  const n = pts.length, mx = sx / n, my = sy / n;
  let cxy = 0, cxx = 0, cyy = 0;
  pts.forEach(([x, y]) => { cxy += (x - mx) * (y - my); cxx += (x - mx) * (x - mx); cyy += (y - my) * (y - my); });
  return { cells_populated: cells.size, corr_xy: Number((cxy / Math.sqrt(cxx * cyy)).toFixed(4)), n };
}
// 범례 DOM 덤프: 구역 제목 · 행(이름, RO 배지, 꺼짐 여부) · 구역 토글 버튼
function legendDump() {
  return byId("legend").children.map((c) => {
    if (c.className === "sec-head") {
      const kids = c.children;
      return { h: kids.length ? kids[0].textContent : c.textContent, toggle: kids.length > 1 ? kids[1].textContent : null };
    }
    if (String(c.className).indexOf("row") === 0 && c.children.length >= 2) {
      return { row: c.children[1].textContent, title: c.children[1].title || "", ro: c.children.some((k) => k.className === "ro-pill"),
        off: String(c.className).indexOf(" off") >= 0 };
    }
    return { h: c.textContent };
  });
}
global.window.__ARODAM_ATLAS_TEST__ = {};
global.document = { getElementById: byId, querySelector: () => byId("header"), querySelectorAll: () => [],
  createElement: (t) => (t === "canvas" ? mkCanvas() : mkEl(t)), createTextNode: (s) => ({ s }), documentElement: byId("html"), body: byId("body") };

new Function(js)();
function run(n) { for (let i = 0; i < n; i++) { frame++; global.__raf(); } }
function key(k) { (winLs.keydown || []).forEach((f) => f({ key: k, target: {} })); }
function capture() { recording = true; arcs.length = 0; run(1); recording = false; return arcs.slice(); }
function zoomText() { return byId("zoom-ind").textContent; }
const canvas = byId("stage");
const out = {};
const hook = window.__ARODAM_ATLAS_TEST__;
function spread(vals) { return Math.max(...vals) - Math.min(...vals); }
run(2);
const a3 = capture();
out.default_view_button = byId("btn-view-mode").textContent;
out.initial_in_view = a3.length > 0 && a3.every(([x, y]) => x >= -5 && x <= 1605 && y >= -5 && y <= 905);
// pos3d(3축 은하) · pos2d(평면 트리) 지표
const N3 = hook.nodes();
const xyS = Math.max(spread(N3.map((n) => n.x3)), spread(N3.map((n) => n.y3)));
out.z_spread_ratio_3d = Number((spread(N3.map((n) => n.z3)) / xyS).toFixed(3));
out.pos3d_differs = N3.filter((n) => Math.hypot(n.x3 - n.x2, n.y3 - n.y2) > 1).length / N3.length;
out.pos2d_has_z = N3.some((n) => n.z2 !== undefined && n.z2 !== 0);
out.metrics = hook.metrics();
out.view3d = hook.view();
out.star_arcs = starStats.arcs;
out.star_canvases = starStats.canvases;
out.star_dark = starUniformity(starStats.pts, 1600, 900);
out.star_dark_nebula = starStats.stops.slice(0, 3);
out.banner_texts = texts.filter((s) => s.indexOf("[") === 0);
// 범례 2구역 + 로컬 폴더 전체 토글
out.legend = legendDump();
const legendBox = byId("legend");
const localHead = legendBox.children.find((c) => c.className === "sec-head" && c.children.length > 1);
localHead.children[1].fire("click", { stopPropagation() {} });
out.legend_after_hide_all = legendDump();
out.prefs_hidden_after_hide_all = Object.keys(JSON.parse(window.localStorage.getItem("arodam_atlas_prefs_v1")).hiddenFolders || {})
  .filter((k) => JSON.parse(window.localStorage.getItem("arodam_atlas_prefs_v1")).hiddenFolders[k]).sort();
legendBox.children.find((c) => c.className === "sec-head" && c.children.length > 1).children[1].fire("click", { stopPropagation() {} });
out.legend_after_show_all = legendDump();
const p3 = hook.proj().map((p) => [p.px, p.py, p.ps]);
out.ps_range_3d = [Math.min(...p3.map((p) => p[2])), Math.max(...p3.map((p) => p[2]))].map((v) => Number(v.toFixed(3)));
key("3"); run(3);
out.view2d = hook.view();
// 2D 도착: 투영 = pos2d 그대로(회전·원근 없음, ps = 1)
const p2 = hook.proj();
out.morph2d_max_err = Math.max(...N3.map((n, i) => Math.hypot(p2[i].px - n.x2, p2[i].py - n.y2, p2[i].ps - 1)));
out.morph2d_moved = N3.filter((n, i) => Math.hypot(p2[i].px - p3[i][0], p2[i].py - p3[i][1]) > 1).length / N3.length;
out.after_key3_button = byId("btn-view-mode").textContent;
out.rotate_disabled_2d = byId("btn-rotate").disabled;
// 첫 방문 자동 접기(하위 30건 이상) 확인 후 전부 펼쳐서 겹침 검사
out.auto_folded_visible = new Set(capture().map(([x, y]) => x.toFixed(1) + "," + y.toFixed(1))).size;
byId("btn-collapse-big").fire("click"); run(2);
// 2D 겹침 검사: 서로 다른 노드 중심 사이 최소 거리(px, 화면 맞춤 상태)
const cen = new Map();
capture().forEach(([x, y, r]) => { const k = x.toFixed(2) + "," + y.toFixed(2); if (!cen.has(k)) { cen.set(k, [x, y]); } });
const P = [...cen.values()];
let minD = 1e9;
for (let i = 0; i < P.length; i++) { for (let j = i + 1; j < P.length; j++) { const d = Math.hypot(P[i][0] - P[j][0], P[i][1] - P[j][1]); if (d < minD) { minD = d; } } }
out.distinct_nodes_2d = P.length;
out.min_center_dist_2d = Number(minD.toFixed(2));
for (let i = 0; i < 60; i++) { canvas.fire("wheel", { deltaY: -600, deltaMode: 0, clientX: 700, clientY: 400, preventDefault() {} }); }
run(1); out.zoom_max = zoomText();
for (let i = 0; i < 120; i++) { canvas.fire("wheel", { deltaY: 600, deltaMode: 0, clientX: 700, clientY: 400, preventDefault() {} }); }
run(1); out.zoom_min = zoomText();
key("f"); run(2);
const af = capture();
const hit = af.find((a) => a[2] > 2.5 && a[2] < 12);
canvas.fire("dblclick", { clientX: hit[0], clientY: hit[1] }); run(2);
out.dblclick_zoom = zoomText();
out.panel_open_after_dblclick = !byId("panel").classList.contains("hidden");
key("l"); run(2);
out.local_nodes = new Set(capture().map(([x, y]) => x.toFixed(1) + "," + y.toFixed(1))).size;
key("l"); key("Escape"); run(1);
const before = new Set(capture().map(([x, y]) => x.toFixed(1) + "," + y.toFixed(1))).size;
byId("btn-collapse-big").fire("click"); run(2);
const after = new Set(capture().map(([x, y]) => x.toFixed(1) + "," + y.toFixed(1))).size;
out.collapse_big_hides = before - after;
const prefs = JSON.parse(window.localStorage.getItem("arodam_atlas_prefs_v1"));
out.prefs = { viewMode: prefs.viewMode, localOnly: prefs.localOnly, collapsed: prefs.collapsedHubs.length };
byId("btn-reset-prefs").fire("click"); run(3);
out.after_reset_button = byId("btn-view-mode").textContent;
out.after_reset_prefs = window.localStorage.getItem("arodam_atlas_prefs_v1");
// 밝은 테마: 테마 전환 즉시 별하늘을 다시 만든다(옅은 성도 종이 + 같은 시드의 별무리)
const canvasesBefore = starStats.canvases;
byId("btn-theme").fire("click"); run(1);
out.light_theme_attr = byId("html").getAttribute("data-theme");
out.light_rebuilt = starStats.canvases - canvasesBefore;
out.star_light = starUniformity(starStats.pts, 1600, 900);
out.light_stars = starStats.arcs;
out.star_light_nebula = starStats.stops.slice(0, 3);
byId("btn-theme").fire("click"); run(1);
out.dark_rebuilt_again = starStats.canvases - canvasesBefore;
process.stdout.write(JSON.stringify(out));
"""
