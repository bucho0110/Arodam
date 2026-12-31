/* Arodam Atlas (아로담 성도) — 정적 3D 별자리 ↔ 2D 방사형 목차 트리 뷰어. 외부 리소스·동적 코드 실행·HTML 문자열 주입 없음. */
(function () {
  "use strict";
  var DATA = JSON.parse(document.getElementById("arodam-data").textContent);
  var META = DATA.meta || {};
  var I18N = DATA.i18n || {};
  var PREFS_KEY = "arodam_atlas_prefs_v1";
  var defaultLang = (META.lang_default === "en" || META.lang_default === "ko") ? META.lang_default :
    ((navigator.language || "").toLowerCase().indexOf("ko") === 0 ? "ko" : "en");
  var lang = defaultLang;
  var nodes = [], edges = [], byId = {}, byStem = {};
  var KIND_COLORS = {
    constitution: "#fde047", trigger: "#fb923c", memory: "#38bdf8",
    template: "#a3e635", inbox: "#f59e0b", manual: "#94a3b8", handoff: "#f472b6", hub: "#e879f9"
  };
  var FOLDER_PALETTE = ["#38bdf8", "#34d399", "#a78bfa", "#fb923c", "#f472b6", "#22d3ee", "#facc15", "#60a5fa"];
  var scopeColor = {};
  var folderColor = {};
  var hiddenKinds = {};
  var hiddenFolders = {};
  var collapsedHubs = {};
  var prefsLoaded = false;
  var declutterDone = false;
  var firstFitDone = false;
  var lastEtag = META.etag || "";
  var currentProfile = META.profile || "";
  var toastTimer = null;

  // --- 카메라: 3D 원근(FOCAL)과 2D 화면 확대(cam.k)를 분리한다 ---------------------
  var FOCAL = 900;
  var ZOOM_MIN = 0.12, ZOOM_MAX = 16.0;
  var FIT_MAX = 2.4;
  var BIG_TOC = 25, AUTO_FOLD_TOC = 30, FOLD_MIN_CHILDREN = 4;
  var cam = { x: 0, y: 0, k: 1 };
  var anim = { cam: null, morph: null };
  var TAU = Math.PI * 2;

  // 목차 트리·인접 목록(레이아웃·스포트라이트·접기 공용)
  var tocChildren = [], tocParent = [], tocDesc = [], adj = [], collapsedHidden = [];
  // 노드마다 두 좌표를 둔다: 2D 방사형 목차 트리(x2, y2, z=0) · 3D 은하 성단(x3, y3, z3)
  var worldR2 = 600, worldR3 = 480;
  var GOLDEN = Math.PI * (3 - Math.sqrt(5));

  // --- 쿼터니언 360° 자유 회전 (오일러 pitch 클램프·짐벌 락 없음) ----------------
  function qMul(a, b) {
    return [
      a[0] * b[0] - a[1] * b[1] - a[2] * b[2] - a[3] * b[3],
      a[0] * b[1] + a[1] * b[0] + a[2] * b[3] - a[3] * b[2],
      a[0] * b[2] - a[1] * b[3] + a[2] * b[0] + a[3] * b[1],
      a[0] * b[3] + a[1] * b[2] - a[2] * b[1] + a[3] * b[0]
    ];
  }
  function qNorm(q) {
    var l = Math.hypot(q[0], q[1], q[2], q[3]) || 1;
    return [q[0] / l, q[1] / l, q[2] / l, q[3] / l];
  }
  function qAxis(ax, ay, az, rad) {
    var h = rad * 0.5, s = Math.sin(h);
    return [Math.cos(h), ax * s, ay * s, az * s];
  }
  function qSlerp(a, b, t) {
    var d = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3];
    var bb = b;
    if (d < 0) { d = -d; bb = [-b[0], -b[1], -b[2], -b[3]]; }
    if (d > 0.9995) {
      return qNorm([a[0] + (bb[0] - a[0]) * t, a[1] + (bb[1] - a[1]) * t, a[2] + (bb[2] - a[2]) * t, a[3] + (bb[3] - a[3]) * t]);
    }
    var th = Math.acos(d), s = Math.sin(th);
    var wa = Math.sin((1 - t) * th) / s, wb = Math.sin(t * th) / s;
    return [a[0] * wa + bb[0] * wb, a[1] * wa + bb[1] * wb, a[2] * wa + bb[2] * wb, a[3] * wa + bb[3] * wb];
  }
  var Q_IDENTITY = [1, 0, 0, 0];
  function initQuat() {
    // 3축 은하 성단을 살짝 위에서 비스듬히 바라보는 기본 시점
    return qNorm(qMul(qAxis(1, 0, 0, -0.42), qAxis(0, 1, 0, 0.35)));
  }
  function trackballRotate(q, dx, dy) {
    var ry = qAxis(0, 1, 0, -dx * 0.0055);
    var rx = qAxis(1, 0, 0, dy * 0.0055);
    return qNorm(qMul(rx, qMul(ry, q)));
  }

  var state = {
    q: initQuat(), q3: null, viewMode: "3d", morphT: 1,
    rotate: true, labels: true, folderLabels: true, showEdges: true, showToc: true, showPair: true, query: "",
    localOnly: false, selected: -1, hover: -1, drag: null
  };
  var pointers = {};
  var pinch = null;
  var canvas = document.getElementById("stage");
  var ctx = canvas.getContext("2d");
  var proj = [];
  var starCanvas = null, starCount = 0, starTheme = "";
  var lastZoomShown = -1;

  function t(key) {
    var d = I18N[lang] || {};
    return Object.prototype.hasOwnProperty.call(d, key) ? d[key] : key;
  }
  function fmt(key, vals) {
    return t(key).replace(/\{(\w+)\}/g, function (_m, k) { return Object.prototype.hasOwnProperty.call(vals, k) ? String(vals[k]) : ""; });
  }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) { e.className = cls; }
    if (text !== undefined && text !== null) { e.textContent = String(text); }
    return e;
  }
  function hash(str) {
    var h = 2166136261;
    for (var i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
    return (h >>> 0) / 4294967295;
  }
  function clamp(v, lo, hi) { return v < lo ? lo : (v > hi ? hi : v); }
  var hexRgbCache = {};
  function hexA(hex, a) {
    var rgb = hexRgbCache[hex];
    if (!rgb) {
      var m = /^#([0-9a-f]{6})$/i.exec(String(hex || ""));
      var v = m ? parseInt(m[1], 16) : 0xcbd5e1;
      rgb = ((v >> 16) & 255) + "," + ((v >> 8) & 255) + "," + (v & 255);
      hexRgbCache[hex] = rgb;
    }
    return "rgba(" + rgb + "," + a.toFixed(3) + ")";
  }
  function easeOut(x) { return 1 - Math.pow(1 - x, 3); }
  function easeInOut(x) { return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2; }
  function nowMs() { return (window.performance && window.performance.now) ? window.performance.now() : Date.now(); }
  function showToast(msg) {
    var box = document.getElementById("toast");
    if (!box) { return; }
    box.textContent = String(msg || "");
    box.classList.add("show");
    if (toastTimer) { window.clearTimeout(toastTimer); }
    toastTimer = window.setTimeout(function () { box.classList.remove("show"); }, 2200);
  }
  // --- 출처 폴더: 아로담 브레인 내부 루트 ↔ 연결된 로컬 폴더(@local/<별칭>, 읽기 전용) ----------
  var LOCAL_PREFIX = "@local/";
  function kbRootLabel() { return (META && META.kb_root) || "KNOWLEDGE"; }
  function isLocalRoot(sr) { return String(sr || "").indexOf(LOCAL_PREFIX) === 0; }
  function localAlias(sr) { var a = String(sr || "").slice(LOCAL_PREFIX.length); return a || String(sr || ""); }
  function cmpAlpha(a, b) {
    var la = String(a).toLowerCase(), lb = String(b).toLowerCase();
    if (la !== lb) { return la < lb ? -1 : 1; }
    return a < b ? -1 : (a > b ? 1 : 0);
  }
  // 범례 2구역: ① 아로담 브레인(길잡이별 → 기억 저장소 → 라우팅 → 클라우드 문서 폴더(가나다) → 가상) ② 로컬 폴더(별칭 가나다)
  function folderSections(present) {
    var kb = kbRootLabel(), fixed = { constitution: 1, routing: 1, virtual: 1 };
    fixed[kb] = 1;
    var cloud = [], local = [];
    present.forEach(function (sr) {
      if (isLocalRoot(sr)) { local.push(sr); } else if (!fixed[sr]) { cloud.push(sr); }
    });
    cloud.sort(cmpAlpha);
    local.sort(function (a, b) { return cmpAlpha(localAlias(a), localAlias(b)); });
    var brain = [];
    ["constitution", kb, "routing"].forEach(function (k) { if (present.indexOf(k) >= 0 && brain.indexOf(k) < 0) { brain.push(k); } });
    brain = brain.concat(cloud);
    if (present.indexOf("virtual") >= 0) { brain.push("virtual"); }
    return { brain: brain, local: local };
  }
  // 짧은 표시 이름(범례·패널 배지). 로컬 폴더는 @local/ 접두를 떼고 별칭만 보인다.
  function folderNameOf(sr) {
    if (sr === "constitution") { return t("folder_constitution"); }
    if (sr === "routing") { return t("folder_routing"); }
    if (sr === "virtual") { return t("folder_virtual"); }
    if (sr && sr === kbRootLabel()) { return t("folder_knowledge"); }
    if (isLocalRoot(sr)) { return localAlias(sr); }
    return sr || t("unknown");
  }
  // 캔버스 폴더 배너·툴팁용: 로컬 폴더는 "<별칭> · 로컬"(KO) / "<별칭> · RO"(EN)
  function folderLabelOf(sr) {
    if (isLocalRoot(sr)) { return localAlias(sr) + " · " + t("folder_local_badge"); }
    return folderNameOf(sr);
  }

  // --- localStorage 보기 설정 저장 · 복원 --------------------------------------
  function loadPrefs() {
    try {
      var raw = window.localStorage.getItem(PREFS_KEY);
      if (!raw) { return; }
      var p = JSON.parse(raw);
      if (!p || typeof p !== "object") { return; }
      prefsLoaded = true;
      if (p.hiddenKinds && typeof p.hiddenKinds === "object") { hiddenKinds = Object.assign({}, p.hiddenKinds); }
      if (p.hiddenFolders && typeof p.hiddenFolders === "object") { hiddenFolders = Object.assign({}, p.hiddenFolders); }
      if (typeof p.showEdges === "boolean") { state.showEdges = p.showEdges; }
      if (typeof p.showToc === "boolean") { state.showToc = p.showToc; }
      if (typeof p.showPair === "boolean") { state.showPair = p.showPair; }
      if (typeof p.labels === "boolean") { state.labels = p.labels; }
      if (typeof p.folderLabels === "boolean") { state.folderLabels = p.folderLabels; }
      if (typeof p.rotate === "boolean") { state.rotate = p.rotate; }
      if (typeof p.localOnly === "boolean") { state.localOnly = p.localOnly; }
      if (p.viewMode === "2d") { state.viewMode = "2d"; state.morphT = 0; state.q = Q_IDENTITY.slice(); }
      if (Array.isArray(p.collapsedHubs)) {
        collapsedHubs = {};
        p.collapsedHubs.forEach(function (id) { if (typeof id === "string") { collapsedHubs[id] = true; } });
      }
      if (p.lang === "ko" || p.lang === "en") { lang = p.lang; }
      if (p.theme === "dark" || p.theme === "light") { document.documentElement.setAttribute("data-theme", p.theme); }
    } catch (_e) {}
  }
  function savePrefs() {
    prefsLoaded = true;
    try {
      window.localStorage.setItem(PREFS_KEY, JSON.stringify({
        hiddenKinds: hiddenKinds,
        hiddenFolders: hiddenFolders,
        showEdges: state.showEdges,
        showToc: state.showToc,
        showPair: state.showPair,
        labels: state.labels,
        folderLabels: state.folderLabels,
        rotate: state.rotate,
        viewMode: state.viewMode,
        localOnly: state.localOnly,
        collapsedHubs: Object.keys(collapsedHubs),
        lang: lang,
        theme: document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark"
      }));
    } catch (_e) {}
  }
  // 처음 방문(저장된 설정 없음) + 참고 문서 80건 초과: 문서를 통째로 숨기지 않고 초대형 목차만 접는다
  function applyDefaultDeclutter() {
    if (prefsLoaded || declutterDone) { return; }
    declutterDone = true;
    var manCount = nodes.filter(function (n) { return n.kind === "manual"; }).length;
    if (manCount > 80) {
      nodes.forEach(function (n, i) {
        if (isCollapsible(i) && tocDesc[i] >= AUTO_FOLD_TOC) { collapsedHubs[n.id] = true; }
      });
    }
  }
  function resetPrefs() {
    hiddenKinds = {};
    hiddenFolders = {};
    collapsedHubs = {};
    prefsLoaded = false;
    declutterDone = true;
    state.showEdges = true;
    state.showToc = true;
    state.showPair = true;
    state.labels = true;
    state.folderLabels = true;
    state.rotate = true;
    state.localOnly = false;
    state.viewMode = "3d";
    state.morphT = 1;
    state.q = initQuat();
    state.q3 = null;
    anim.morph = null;
    state.query = "";
    queryAncestors = {};
    queryHits = [];
    queryCursor = -1;
    var qEl = document.getElementById("q");
    if (qEl) { qEl.value = ""; }
    document.documentElement.setAttribute("data-theme", "dark");
    lang = defaultLang;
    try { window.localStorage.removeItem(PREFS_KEY); } catch (_e) {}
    recomputeCollapse();
    applyI18n();
    fitVisible(true);
    showToast(t("reset_defaults_done"));
  }

  // 배경 별하늘: 화면 밖 캔버스에 성운(어두운 테마) 또는 옅은 성도 종이(밝은 테마) + 결정적 별무리를 한 번 그려 두고
  // (resize·테마 전환 때만 다시) 매 프레임 복사만 한다.
  // 별 좌표는 독립 시드 PRNG(mulberry32)로 뽑는다 — 연속 문자열 해시("sx"+i)는 좌표끼리 상관돼 사선 줄무늬가 생겼다.
  function mulberry32(seed) {
    var a = seed >>> 0;
    return function () {
      a = (a + 0x6d2b79f5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  var STAR_SEED = 7331;
  var STAR_TINTS = ["248,250,252", "219,234,254", "254,243,199"];
  var STAR_TINTS_LIGHT = ["15,23,42", "2,132,199"];
  function themeIsDark() { return document.documentElement.getAttribute("data-theme") !== "light"; }
  function buildStarCanvas(w, h, dpr, dark) {
    var sc = document.createElement("canvas");
    sc.width = Math.max(1, Math.floor(w * dpr));
    sc.height = Math.max(1, Math.floor(h * dpr));
    var sx = sc.getContext("2d");
    if (!sx) { return null; }
    sx.setTransform(dpr, 0, 0, dpr, 0, 0);
    var neb = sx.createRadialGradient(w * 0.5, h * 0.46, 0, w * 0.5, h * 0.46, Math.max(w, h) * 0.78);
    if (dark) {
      neb.addColorStop(0, "#0d1730");
      neb.addColorStop(0.55, "#070b16");
      neb.addColorStop(1, "#040710");
    } else {
      // 밝은 테마: 옅은 천체 성도 종이 색조(가독성 우선)
      neb.addColorStop(0, "#eef2ff");
      neb.addColorStop(0.55, "#f8fafc");
      neb.addColorStop(1, "#f1f5f9");
    }
    sx.fillStyle = neb;
    sx.fillRect(0, 0, w, h);
    var rnd = mulberry32(STAR_SEED);
    var count = Math.max(450, Math.round((w * h) / 2300));
    for (var i = 0; i < count; i++) {
      // 한 별에 난수 5개를 늘 같은 순서로 쓴다(테마와 무관하게 같은 별자리)
      var x = rnd() * w, y = rnd() * h, mag = rnd(), r1 = rnd(), r2 = rnd();
      if (mag < 0.07) {
        // 1등성 7%: 1.6~2.0px · 은은한 색조 · 상위 2%는 십자 반짝임
        var size = 1.6 + r1 * 0.4, tint, a;
        if (dark) {
          tint = STAR_TINTS[Math.floor(r2 * STAR_TINTS.length) % STAR_TINTS.length];
          a = 0.58 + r2 * 0.34;
        } else {
          tint = STAR_TINTS_LIGHT[r2 < 0.5 ? 0 : 1];
          a = 0.45 + r2 * 0.23;
        }
        var halo = sx.createRadialGradient(x, y, 0, x, y, size * 2.6);
        halo.addColorStop(0, "rgba(" + tint + "," + (a * (dark ? 0.35 : 0.22)).toFixed(3) + ")");
        halo.addColorStop(1, "rgba(" + tint + ",0)");
        sx.fillStyle = halo;
        sx.fillRect(x - size * 2.6, y - size * 2.6, size * 5.2, size * 5.2);
        sx.fillStyle = "rgba(" + tint + "," + a.toFixed(3) + ")";
        sx.beginPath(); sx.arc(x, y, size * 0.62, 0, TAU); sx.fill();
        if (mag < 0.02) {
          var gl = size * 3.2;
          sx.strokeStyle = "rgba(" + tint + "," + (a * (dark ? 0.42 : 0.3)).toFixed(3) + ")";
          sx.lineWidth = 0.6;
          sx.beginPath();
          sx.moveTo(x - gl, y); sx.lineTo(x + gl, y);
          sx.moveTo(x, y - gl); sx.lineTo(x, y + gl);
          sx.stroke();
        }
      } else {
        // 먼 잔별 93%: 0.9~1.1px
        var fs = 0.9 + r1 * 0.2;
        if (dark) {
          sx.fillStyle = "rgba(226,232,240," + (0.16 + r2 * 0.32).toFixed(3) + ")";
        } else {
          sx.fillStyle = "rgba(51,65,85," + (0.16 + r2 * 0.22).toFixed(3) + ")";
        }
        sx.beginPath(); sx.arc(x, y, fs * 0.55, 0, TAU); sx.fill();
      }
    }
    starCount = count;
    return sc;
  }
  function rebuildStars() {
    var dark = themeIsDark();
    starTheme = dark ? "dark" : "light";
    try {
      starCanvas = buildStarCanvas(window.innerWidth, window.innerHeight, window.devicePixelRatio || 1, dark);
    } catch (_e) { starCanvas = null; }
  }

  // 포인터 문자열 정리: 제어·제로폭·BiDi·Unicode Tags·백틱·괄호 제거
  function cleanPointer(s, max) {
    var out = String(s || "").replace(/[\u0000-\u001f\u007f-\u009f\u00ad\u034f\u180e\u200b-\u200f\u2028-\u202e\u2060-\u2064\u2066-\u2069\ufeff]/g, "");
    out = out.replace(/\udb40[\udc00-\udc7f]/g, "").replace(/[`<>\[\](){}|*$!\\]/g, "");
    return out.length > max ? out.slice(0, max) : out;
  }
  function localTime(iso) {
    if (!iso) { return ""; }
    var d = new Date(iso);
    return isNaN(d.getTime()) ? String(iso) : d.toLocaleString(lang === "ko" ? "ko-KR" : "en-US");
  }

  // --- 그래프 색인: 목차 트리(toc: 상위 → 하위) · 하위 문서 수 · 1단계 인접 ----------
  function buildGraphIndex() {
    var N = nodes.length, i;
    tocChildren = new Array(N); tocParent = new Array(N); tocDesc = new Array(N); adj = new Array(N);
    for (i = 0; i < N; i++) { tocChildren[i] = []; tocParent[i] = -1; tocDesc[i] = -1; adj[i] = []; }
    var seen = {};
    edges.forEach(function (e) {
      var a = e[0], b = e[1];
      if (!nodes[a] || !nodes[b] || a === b) { return; }
      var key = a < b ? a + ":" + b : b + ":" + a;
      if (!seen[key]) { seen[key] = true; adj[a].push(b); adj[b].push(a); }
      if (e[2] === "toc" && tocParent[b] < 0) { tocParent[b] = a; tocChildren[a].push(b); }
    });
    var visiting = {};
    function countDesc(x) {
      if (tocDesc[x] >= 0) { return tocDesc[x]; }
      if (visiting[x]) { return 0; }
      visiting[x] = true;
      var c = 0;
      tocChildren[x].forEach(function (ch) { c += 1 + countDesc(ch); });
      visiting[x] = false;
      tocDesc[x] = c;
      return c;
    }
    for (i = 0; i < N; i++) { countDesc(i); }
  }
  function isCollapsible(i) { return !!(tocChildren[i] && tocChildren[i].length >= FOLD_MIN_CHILDREN); }
  function isTocHub(i) { return !!(tocChildren[i] && tocChildren[i].length > 0); }
  function recomputeCollapse() {
    collapsedHidden = new Array(nodes.length);
    nodes.forEach(function (n, i) {
      if (!collapsedHubs[n.id] || !isCollapsible(i)) { return; }
      var stack = tocChildren[i].slice(), guard = 0;
      while (stack.length && guard < 100000) {
        var c = stack.pop(); guard++;
        if (collapsedHidden[c]) { continue; }
        collapsedHidden[c] = true;
        Array.prototype.push.apply(stack, tocChildren[c]);
      }
    });
  }
  function toggleCollapse(i) {
    var n = nodes[i];
    if (!n || !isCollapsible(i)) { return; }
    if (collapsedHubs[n.id]) { delete collapsedHubs[n.id]; } else { collapsedHubs[n.id] = true; }
    recomputeCollapse();
    savePrefs();
    syncToggleButtons();
    if (state.selected === i) { showPanel(i); }
  }
  function bigHubs() {
    var out = [];
    nodes.forEach(function (_n, i) { if (isCollapsible(i) && tocDesc[i] >= BIG_TOC) { out.push(i); } });
    return out;
  }

  // --- 2D 배치: 제약 방사형 목차 트리 (완전 평면 · 겹침 0) ------------------------------
  // 링0 길잡이별(R 0~44) · 링1 트리거(R 135~175) · 링2 기억(R 230~310, 스코프 쐐기 + 이웃 당김)
  // 링3+ 참고 문서(R ≥ 400): 목차 허브마다 √(하위 수)+1.5 비례 쐐기, 허브 바깥으로 위성 호(최대 22개/줄)
  function setPolar(n, r, th) {
    n.x = Math.cos(th) * r;
    n.y = Math.sin(th) * r;
  }
  function angWrap(a) {
    while (a > Math.PI) { a -= TAU; }
    while (a <= -Math.PI) { a += TAU; }
    return a;
  }
  function roleOrder(r) { return r === "toc" ? 0 : (r === "current" ? 1 : (r === "prior_ref" ? 2 : 3)); }
  function smartKey(n) {
    var folder = String(n.folder_path || "").toLowerCase();
    var pk = String(n.pair_key || n.title || n.path || "").toLowerCase();
    return folder + "\u0001" + pk + "\u0001" + roleOrder(n.version_role) + "\u0001" + String(n.title || "").toLowerCase();
  }
  function byKey(keyFn) {
    return function (a, b) {
      var ka = keyFn(a), kb = keyFn(b);
      return ka < kb ? -1 : (ka > kb ? 1 : a.idx - b.idx);
    };
  }

  function layoutCores(cores) {
    var nc = cores.length;
    var R = Math.min(44, 12 + nc * 5);
    cores.forEach(function (n, idx) {
      if (nc === 1) { n.x = 0; n.y = 0; return; }
      var ang = (idx / nc) * TAU - Math.PI / 2;
      n.x = Math.cos(ang) * R;
      n.y = Math.sin(ang) * R;
    });
  }

  // 기억·템플릿·_inbox·인계를 스코프별 무리로 나눈다(2D 쐐기 · 3D 구면 구역 공용)
  function memoryGroups(mems) {
    var groups = {}, order = [];
    var scopeIdx = {};
    (META.scopes || []).forEach(function (s, i) { scopeIdx[s.id] = i; });
    mems.forEach(function (n) {
      var g = (n.kind === "handoff" || n.kind === "hub") ? "~handoff" : ("scope:" + (n.scope || "misc"));
      if (!groups[g]) { groups[g] = []; order.push(g); }
      groups[g].push(n);
    });
    order.sort(function (a, b) {
      var ia = a === "~handoff" ? 1e6 : (Object.prototype.hasOwnProperty.call(scopeIdx, a.slice(6)) ? scopeIdx[a.slice(6)] : 1e5);
      var ib = b === "~handoff" ? 1e6 : (Object.prototype.hasOwnProperty.call(scopeIdx, b.slice(6)) ? scopeIdx[b.slice(6)] : 1e5);
      return ia !== ib ? ia - ib : (a < b ? -1 : 1);
    });
    return { groups: groups, order: order };
  }
  function memKey(n) {
    return (n.kind === "hub" ? "0" : "1") + String(n.folder_path || "").toLowerCase() + "\u0001" + String(n.title || "").toLowerCase();
  }
  function memoryLinks(mems) {
    var inRing = {};
    mems.forEach(function (n) { inRing[n.idx] = true; });
    return edges.filter(function (e) { return inRing[e[0]] && inRing[e[1]] && (e[2] === "wikilink" || e[2] === "handoff"); });
  }

  function layoutMemories(mems) {
    if (!mems.length) { return; }
    var mg = memoryGroups(mems), groups = mg.groups, order = mg.order;
    var G = order.length, gap = G > 1 ? 0.05 : 0;
    var wsum = 0;
    order.forEach(function (g) { wsum += Math.sqrt(groups[g].length) + 1; });
    var span = TAU - G * gap;
    var a = Math.PI * 0.75;
    var R0 = 230, R1 = 310;
    order.forEach(function (g) {
      var list = groups[g].slice().sort(byKey(memKey));
      var ws = (Math.sqrt(list.length) + 1) / wsum * span;
      var a0 = a, a1 = a + ws;
      a = a1 + gap;
      var c = list.length;
      var arc = ((R0 + R1) / 2) * ws;
      var cap = Math.max(1, Math.floor(arc / 24));
      var rows = Math.max(1, Math.ceil(c / cap));
      var rStep = rows > 1 ? Math.max(18, (R1 - R0) / (rows - 1)) : 0;
      var cols = Math.ceil(c / rows);
      list.forEach(function (n, k) {
        var col = Math.floor(k / rows), row = k % rows;
        var th = a0 + ((col + 0.5 + (row % 2) * 0.35) / Math.max(1, cols)) * ws;
        var r = R0 + row * rStep;
        if (n.kind === "hub") { th = (a0 + a1) / 2; r = R0; }
        n._mid = (a0 + a1) / 2; n._half = ws / 2;
        n._rmin = R0; n._rmax = Math.max(R1, R0 + (rows - 1) * rStep);
        n.x = Math.cos(th) * r; n.y = Math.sin(th) * r;
      });
    });
    // 결정적 경량 이웃 당김: 위키링크·인계 연결은 끌어당기고, 링 안 노드끼리는 살짝 밀어낸다
    var links = memoryLinks(mems);
    var allPairs = mems.length <= 450;
    // 앞 26회는 당김+밀어냄, 뒤 12회는 밀어냄만(쐐기 경계에 몰린 노드를 확실히 떼어 놓는다)
    for (var it = 0; it < 38; it++) {
      if (it < 26) links.forEach(function (e) {
        var p = nodes[e[0]], q = nodes[e[1]];
        var dx = q.x - p.x, dy = q.y - p.y, d = Math.hypot(dx, dy) || 1;
        if (d <= 34) { return; }
        var f = Math.min((d - 34) * 0.05, 5) / d;
        p.x += dx * f; p.y += dy * f; q.x -= dx * f; q.y -= dy * f;
      });
      for (var i = 0; i < mems.length; i++) {
        var p2 = mems[i];
        for (var j = i + 1; j < mems.length; j++) {
          var q2 = mems[j];
          if (!allPairs && p2._mid !== q2._mid) { continue; }
          var ddx = q2.x - p2.x, ddy = q2.y - p2.y;
          if (Math.abs(ddx) > 26 || Math.abs(ddy) > 26) { continue; }
          var dd = Math.hypot(ddx, ddy);
          if (dd >= 26) { continue; }
          if (dd < 0.01) { ddx = hash(p2.id + q2.id) - 0.5; ddy = 0.5 - hash(q2.id + p2.id); dd = Math.hypot(ddx, ddy) || 1; }
          var push = (26 - dd) * 0.5 / dd;
          p2.x -= ddx * push; p2.y -= ddy * push; q2.x += ddx * push; q2.y += ddy * push;
        }
      }
      mems.forEach(function (n) {
        var r = clamp(Math.hypot(n.x, n.y), n._rmin, n._rmax);
        var th = Math.atan2(n.y, n.x);
        var m = Math.min(0.02, n._half * 0.1);
        var d = clamp(angWrap(th - n._mid), -n._half + m, n._half - m);
        th = n._mid + d;
        n.x = Math.cos(th) * r; n.y = Math.sin(th) * r;
      });
    }
  }

  // 참고 문서 배치 단위: 최상위 목차 허브(하위 트리 통째) + 목차 없는 문서는 출처 폴더별 무리
  function manualUnits(mans, isMan) {
    var srIdx = {};
    (META.source_roots || []).forEach(function (sr, i) { srIdx[sr] = i; });
    var units = [], loose = {}, looseOrder = [];
    mans.forEach(function (n) {
      var i = n.idx;
      var parentIsMan = tocParent[i] >= 0 && isMan[tocParent[i]];
      if (parentIsMan) { return; }
      if (tocChildren[i].length) {
        units.push({ hub: n, size: 1 + tocDesc[i], sr: n.source_root || "", key: String(n.title || "").toLowerCase() });
      } else {
        var sr = n.source_root || "";
        if (!loose[sr]) { loose[sr] = []; looseOrder.push(sr); }
        loose[sr].push(n);
      }
    });
    looseOrder.forEach(function (sr) {
      units.push({ list: loose[sr], size: loose[sr].length, sr: sr, key: "\uffff" });
    });
    units.sort(function (a, b) {
      var ia = Object.prototype.hasOwnProperty.call(srIdx, a.sr) ? srIdx[a.sr] : 1e5;
      var ib = Object.prototype.hasOwnProperty.call(srIdx, b.sr) ? srIdx[b.sr] : 1e5;
      if (ia !== ib) { return ia - ib; }
      if (a.sr !== b.sr) { return a.sr < b.sr ? -1 : 1; }
      return a.key < b.key ? -1 : (a.key > b.key ? 1 : 0);
    });
    return units;
  }
  function manKids(h, isMan) {
    return tocChildren[h.idx].filter(function (c) { return isMan[c]; }).map(function (c) { return nodes[c]; });
  }

  function layoutManuals(mans) {
    if (!mans.length) { return; }
    var isMan = {};
    mans.forEach(function (n) { isMan[n.idx] = true; });
    var units = manualUnits(mans, isMan);
    var U = units.length, gap = U > 1 ? 0.025 : 0;
    var wsum = 0;
    units.forEach(function (u) { u.w = Math.sqrt(u.size) + 1.5; wsum += u.w; });
    var span = TAU - U * gap;
    var R3 = Math.max(400, (U * 40) / TAU);
    var ROWGAP = 30, SPACING = 24;

    function placeRows(list, a0, a1, rStart) {
      if (!list.length) { return rStart - ROWGAP; }
      var margin = Math.min(0.012, (a1 - a0) * 0.08);
      var A0 = a0 + margin, A1 = a1 - margin, sp = Math.max(0.0001, A1 - A0), mid = (A0 + A1) / 2;
      var k = 0, row = 0, r = rStart, prevFolder = null;
      while (k < list.length) {
        var cap = clamp(Math.floor((r * sp) / SPACING), 1, 22);
        var count = Math.min(cap, list.length - k);
        var step = Math.min(sp / count, 34 / r);
        var start = mid - (step * count) / 2;
        for (var j = 0; j < count; j++) {
          var n = list[k + j];
          var th = start + (j + 0.5) * step;
          setPolar(n, r, th);
          var folder = String(n.folder_path || "");
          n.lead = folder !== prevFolder;
          prevFolder = folder;
        }
        k += count; row++; r += ROWGAP;
      }
      return r - ROWGAP;
    }
    function placeHub(h, a0, a1, r) {
      var mid = (a0 + a1) / 2;
      setPolar(h, r, mid);
      h.lead = true;
      var kids = manKids(h, isMan);
      var leaves = kids.filter(function (c) { return !tocChildren[c.idx].length; }).sort(byKey(smartKey));
      var subs = kids.filter(function (c) { return tocChildren[c.idx].length > 0; }).sort(byKey(smartKey));
      var rEnd = placeRows(leaves, a0, a1, r + 48);
      if (!subs.length) { return; }
      var sw = 0;
      subs.forEach(function (s) { s._w = Math.sqrt(1 + tocDesc[s.idx]) + 1.5; sw += s._w; });
      var sgap = subs.length > 1 ? Math.min(0.012, (a1 - a0) * 0.04) : 0;
      var sspan = (a1 - a0) - sgap * (subs.length - 1);
      var a = a0;
      var rSub = leaves.length ? rEnd + 64 : r + 70;
      subs.forEach(function (s) {
        var ws = s._w / sw * sspan;
        placeHub(s, a, a + ws, rSub);
        a += ws + sgap;
      });
    }
    var a = -Math.PI / 2;
    units.forEach(function (u) {
      var ws = u.w / wsum * span;
      if (u.hub) {
        placeHub(u.hub, a, a + ws, R3);
      } else {
        placeRows(u.list.slice().sort(byKey(smartKey)), a, a + ws, R3);
      }
      a += ws + gap;
    });
  }

  function layoutTriggers(triggers) {
    var nt = triggers.length;
    if (!nt) { return; }
    var withPref = [], noPref = [];
    triggers.forEach(function (n) {
      var sx = 0, sy = 0, c = 0;
      adj[n.idx].forEach(function (j) {
        var m = nodes[j];
        if (!m || m.kind === "trigger" || m.kind === "constitution") { return; }
        var r = Math.hypot(m.x, m.y);
        if (r < 1) { return; }
        sx += m.x / r; sy += m.y / r; c++;
      });
      if (c) { n._pref = Math.atan2(sy, sx); withPref.push(n); } else { n._pref = null; noPref.push(n); }
    });
    withPref.sort(function (a, b) { return a._pref - b._pref || a.idx - b.idx; });
    var list = withPref.concat(noPref);
    var bs = 0, bc = 0;
    list.forEach(function (n, k) {
      if (n._pref === null) { return; }
      var off = n._pref - (TAU * k) / nt;
      bs += Math.sin(off); bc += Math.cos(off);
    });
    var base = (bs || bc) ? Math.atan2(bs, bc) : -Math.PI / 2;
    list.forEach(function (n, k) {
      var th = base + (TAU * k) / nt;
      var r = nt > 8 ? (k % 2 ? 175 : 135) : 155;
      n.x = Math.cos(th) * r;
      n.y = Math.sin(th) * r;
    });
  }

  // --- 3D 배치: 진짜 3축 은하 성단 (2D와 다른 배치 · 겹침 허용 · R³ 부피로 촘촘하게) ----------
  // 중심(R 0~42) 길잡이별 · 안쪽 껍질 트리거(R 145 황금 구면) · 기억 성단(R 175~260, 스코프별 구면 구역 + 3D 용수철)
  // 바깥(R 300~470) 목차 허브 = 황금 구면 행성계, 하위 문서는 허브를 감싼 작은 3D 위성 구름
  function norm3(a) { var l = Math.hypot(a[0], a[1], a[2]) || 1; return [a[0] / l, a[1] / l, a[2] / l]; }
  function cross3(a, b) { return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]; }
  function basis3(d) {
    var u = norm3(cross3(d, Math.abs(d[1]) < 0.9 ? [0, 1, 0] : [1, 0, 0]));
    return [u, cross3(d, u)];
  }
  function capDir(d, b, rr, ang) {
    var c = Math.cos(ang) * rr, s = Math.sin(ang) * rr;
    return norm3([d[0] + b[0][0] * c + b[1][0] * s, d[1] + b[0][1] * c + b[1][1] * s, d[2] + b[0][2] * c + b[1][2] * s]);
  }
  // 황금(피보나치) 구면: 위도 -1~+1 전체에 고르게 흩어진 방향 k/N
  function sphereDir(k, N, phase) {
    var y = N <= 1 ? 0 : 1 - (2 * (k + 0.5)) / N;
    var r = Math.sqrt(Math.max(0, 1 - y * y));
    var ph = k * GOLDEN + (phase || 0);
    return [Math.cos(ph) * r, y, Math.sin(ph) * r];
  }
  function set3(n, x, y, z) { n.x3 = x; n.y3 = y; n.z3 = z; }
  function cloudRadius(c) { return 36 + Math.cbrt(Math.max(1, c)) * 26; }
  // 정렬 순서가 공간에서도 이웃하도록(현행·구버전 짝이 붙도록) 구면 나선을 따라 겹겹이 두르는 위성 구름
  function placeCloud(list, cx, cy, cz, cloudR, seed) {
    var c = list.length;
    if (!c) { return; }
    var shells = Math.max(1, Math.round(Math.cbrt(c) / 2.2));
    var wts = [], wsum = 0, s;
    for (s = 0; s < shells; s++) { var f = (s + 1) / shells; wts.push(f * f); wsum += f * f; }
    var k = 0, ph = hash(seed) * TAU;
    for (s = 0; s < shells && k < c; s++) {
      var m = s === shells - 1 ? c - k : Math.min(c - k, Math.max(1, Math.round((c * wts[s]) / wsum)));
      var rad = cloudR * (shells === 1 ? 1 : 0.45 + (0.55 * (s + 1)) / shells);
      for (var j = 0; j < m; j++) {
        var y = m === 1 ? 0 : 1 - (2 * (j + 0.5)) / m;
        var th = Math.acos(clamp(y, -1, 1)), sr = Math.sin(th);
        var phi = Math.sqrt(m * Math.PI) * th + ph + s * 1.3;
        set3(list[k + j], cx + Math.cos(phi) * sr * rad, cy + y * rad, cz + Math.sin(phi) * sr * rad);
      }
      k += m;
    }
  }

  function layout3DCores(cores) {
    var nc = cores.length;
    var R = Math.min(42, 12 + nc * 6);
    cores.forEach(function (n, k) {
      if (nc === 1) { set3(n, 0, 0, 0); return; }
      var d = sphereDir(k, nc, 0.6);
      set3(n, d[0] * R, d[1] * R, d[2] * R);
    });
  }
  function layout3DTriggers(triggers) {
    var nt = triggers.length;
    triggers.forEach(function (n, k) {
      var d = sphereDir(k, nt, 1.9);
      set3(n, d[0] * 145, d[1] * 145, d[2] * 145);
    });
  }
  function layout3DMemories(mems) {
    if (!mems.length) { return; }
    var mg = memoryGroups(mems), G = mg.order.length;
    var R0 = 175, R1 = 260;
    var capMax = G > 1 ? Math.min(1.15, 2.3 / Math.sqrt(G)) : 1.7;
    mg.order.forEach(function (g, gi) {
      var list = mg.groups[g].slice().sort(byKey(memKey)), c = list.length;
      var d = sphereDir(gi, G, 0.9), b = basis3(d);
      var spread = clamp(0.2 + Math.sqrt(c) * 0.07, 0.22, capMax);
      list.forEach(function (n, k) {
        var dir = capDir(d, b, spread * Math.sqrt((k + 0.5) / c), k * GOLDEN);
        var R = n.kind === "hub" ? R0 : R0 + 8 + hash(n.id + "r3") * (R1 - R0 - 16);
        set3(n, dir[0] * R, dir[1] * R, dir[2] * R);
        n._g3 = gi;
      });
    });
    // 결정적 경량 3D 용수철: 위키링크·인계로 이어진 기억끼리 진짜 3D 성단을 이룬다
    var links = memoryLinks(mems);
    var allPairs = mems.length <= 450;
    for (var it = 0; it < 30; it++) {
      if (it < 22) links.forEach(function (e) {
        var p = nodes[e[0]], q = nodes[e[1]];
        var dx = q.x3 - p.x3, dy = q.y3 - p.y3, dz = q.z3 - p.z3, dd = Math.hypot(dx, dy, dz) || 1;
        if (dd <= 30) { return; }
        var f = Math.min((dd - 30) * 0.05, 6) / dd;
        p.x3 += dx * f; p.y3 += dy * f; p.z3 += dz * f;
        q.x3 -= dx * f; q.y3 -= dy * f; q.z3 -= dz * f;
      });
      for (var i = 0; i < mems.length; i++) {
        var a = mems[i];
        for (var j = i + 1; j < mems.length; j++) {
          var o = mems[j];
          if (!allPairs && a._g3 !== o._g3) { continue; }
          var ex = o.x3 - a.x3, ey = o.y3 - a.y3, ez = o.z3 - a.z3;
          if (Math.abs(ex) > 22 || Math.abs(ey) > 22 || Math.abs(ez) > 22) { continue; }
          var ed = Math.hypot(ex, ey, ez);
          if (ed >= 22) { continue; }
          if (ed < 0.01) { ex = hash(a.id + o.id) - 0.5; ey = 0.5 - hash(o.id + a.id); ez = hash(a.id + "z" + o.id) - 0.5; ed = Math.hypot(ex, ey, ez) || 1; }
          var push = ((22 - ed) * 0.5) / ed;
          a.x3 -= ex * push; a.y3 -= ey * push; a.z3 -= ez * push;
          o.x3 += ex * push; o.y3 += ey * push; o.z3 += ez * push;
        }
      }
      mems.forEach(function (n) {
        var r = Math.hypot(n.x3, n.y3, n.z3) || 1, rc = clamp(r, R0, R1);
        if (rc !== r) { n.x3 *= rc / r; n.y3 *= rc / r; n.z3 *= rc / r; }
      });
    }
  }
  function layout3DManuals(mans) {
    if (!mans.length) { return; }
    var isMan = {};
    mans.forEach(function (n) { isMan[n.idx] = true; });
    var units = manualUnits(mans, isMan), U = units.length;
    function placeHub3(h, x, y, z, dOut, depth) {
      set3(h, x, y, z);
      var kids = manKids(h, isMan);
      var cloudR = cloudRadius(kids.length);
      var leaves = kids.filter(function (c) { return !tocChildren[c.idx].length; }).sort(byKey(smartKey));
      var subs = kids.filter(function (c) { return tocChildren[c.idx].length > 0; }).sort(byKey(smartKey));
      placeCloud(leaves, x, y, z, cloudR, h.id);
      if (!subs.length || depth > 8) { return; }
      var b = basis3(dOut);
      subs.forEach(function (s, si) {
        // 2단 목차 허브: 부모 허브에서 살짝 바깥쪽으로, 저마다 작은 3D 위성 구름을 거느린다
        var sR = cloudRadius(manKids(s, isMan).length);
        var rr = subs.length === 1 ? 0 : 0.6 * Math.sqrt((si + 0.5) / subs.length);
        var dir = capDir(dOut, b, rr, si * GOLDEN + hash(s.id) * 0.5);
        var dist = cloudR * 0.5 + sR * 0.8 + 18;
        placeHub3(s, x + dir[0] * dist, y + dir[1] * dist, z + dir[2] * dist, dir, depth + 1);
      });
    }
    units.forEach(function (u, ui) {
      var d = sphereDir(ui, U, 0.4);
      if (u.hub) {
        var R = clamp(300 + cloudRadius(manKids(u.hub, isMan).length) * 0.5, 300, 470);
        placeHub3(u.hub, d[0] * R, d[1] * R, d[2] * R, d, 0);
      } else {
        var list = u.list.slice().sort(byKey(smartKey));
        var cR = cloudRadius(list.length), RL = clamp(310 + cR * 0.5, 300, 470);
        placeCloud(list, d[0] * RL, d[1] * RL, d[2] * RL, cR, "loose:" + u.sr);
      }
    });
  }

  function layout() {
    var cores = [], triggers = [], mems = [], mans = [];
    nodes.forEach(function (n) {
      n.x = 0; n.y = 0; n.lead = false;
      set3(n, 0, 0, 0);
      if (n.kind === "constitution") { cores.push(n); }
      else if (n.kind === "trigger") { triggers.push(n); }
      else if (n.kind === "manual") { mans.push(n); }
      else { mems.push(n); }
    });
    // pos2d: 평면 방사형 목차 트리(z = 0)
    layoutCores(cores);
    layoutMemories(mems);
    layoutManuals(mans);
    layoutTriggers(triggers);
    var mr2 = 300;
    nodes.forEach(function (n) {
      n.x2 = n.x; n.y2 = n.y;
      var r = Math.hypot(n.x2, n.y2);
      if (r > mr2) { mr2 = r; }
    });
    worldR2 = mr2;
    // pos3d: 3축 은하 성단
    layout3DCores(cores);
    layout3DTriggers(triggers);
    layout3DMemories(mems);
    layout3DManuals(mans);
    var mr3 = 200;
    nodes.forEach(function (n) {
      var r = Math.hypot(n.x3, n.y3, n.z3);
      if (r > mr3) { mr3 = r; }
    });
    worldR3 = mr3;
  }

  function syncBrainSelector() {
    var sel = document.getElementById("brain-sel");
    if (!sel) { return; }
    var profs = META.profiles || [];
    while (sel.firstChild) { sel.removeChild(sel.firstChild); }
    if (profs.length < 2) {
      sel.classList.add("hidden");
      return;
    }
    profs.forEach(function (p) {
      var opt = el("option", null, p.name + (p.is_active_profile ? " ★" : ""));
      opt.value = p.name;
      if (p.name === currentProfile || (!currentProfile && p.selected)) { opt.selected = true; }
      sel.appendChild(opt);
    });
    sel.classList.remove("hidden");
  }

  function load(data) {
    META = Object.assign({}, META, data.meta || {});
    scopeColor = {};
    (META.scopes || []).forEach(function (s) { scopeColor[s.id] = s.color; });
    folderColor = { constitution: "#fde047", routing: "#fb923c" };
    (META.source_roots || []).forEach(function (sr, idx) {
      if (!Object.prototype.hasOwnProperty.call(folderColor, sr)) {
        folderColor[sr] = FOLDER_PALETTE[idx % FOLDER_PALETTE.length];
      }
    });
    nodes = (data.nodes || []).slice();
    edges = (data.edges || []).slice();
    byId = {};
    byStem = {};
    nodes.forEach(function (n, i) {
      n.idx = i; n.deg = 0; n._tw = {}; byId[n.id] = n;
      n._lbl = cleanPointer(n.title || n.path, 40);
      var base = String(n.path || "").split("/").pop().replace(/\.md$/i, "").toLowerCase();
      if (base && !Object.prototype.hasOwnProperty.call(byStem, base)) { byStem[base] = i; }
      var tl = String(n.title || "").toLowerCase();
      if (tl && !Object.prototype.hasOwnProperty.call(byStem, tl)) { byStem[tl] = i; }
    });
    edges.forEach(function (e) { if (nodes[e[0]]) { nodes[e[0]].deg++; } if (nodes[e[1]]) { nodes[e[1]].deg++; } });
    buildGraphIndex();
    layout();
    applyDefaultDeclutter();
    recomputeCollapse();
    recomputeQuery();
    syncBrainSelector();
    renderLegend();
    renderStats(META);
    if (state.selected >= nodes.length) { state.selected = -1; }
  }

  var queryAncestors = {};
  var queryHits = [];
  var queryCursor = -1;
  function recomputeQuery() {
    queryAncestors = {};
    queryHits = [];
    queryCursor = -1;
    if (!state.query) { return; }
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (!baseVisible(n) || !matches(n)) { continue; }
      queryHits.push(i);
      var p = tocParent[i];
      var guard = 0;
      while (p >= 0 && guard < 1000) {
        guard++;
        if (queryAncestors[p]) { break; }
        queryAncestors[p] = true;
        p = tocParent[p];
      }
    }
  }

  function localActive() { return state.localOnly && state.selected >= 0 && !!nodes[state.selected]; }
  function baseVisible(n) {
    if (hiddenKinds[n.kind]) { return false; }
    if (n.scope && hiddenKinds["scope:" + n.scope]) { return false; }
    if (n.source_root && hiddenFolders[n.source_root]) { return false; }
    return true;
  }
  function visible(n) {
    if (!baseVisible(n)) { return false; }
    if (localActive()) {
      var s = state.selected;
      return n.idx === s || adj[s].indexOf(n.idx) >= 0;
    }
    if (n.idx === state.selected) { return true; }
    if (state.query && (matches(n) || queryAncestors[n.idx])) { return true; }
    return !collapsedHidden[n.idx];
  }
  function matches(n) {
    if (!state.query) { return true; }
    var q = state.query.toLowerCase();
    return (n.title || "").toLowerCase().indexOf(q) >= 0 || (n.path || "").toLowerCase().indexOf(q) >= 0 ||
      (n.source_root || "").toLowerCase().indexOf(q) >= 0 ||
      (n.tags || []).join(" ").toLowerCase().indexOf(q) >= 0;
  }
  function colorOf(n) {
    if (n.kind === "constitution") { return KIND_COLORS.constitution; }
    if (n.kind === "trigger") { return KIND_COLORS.trigger; }
    if (n.kind === "manual" && n.source_root && folderColor[n.source_root]) { return folderColor[n.source_root]; }
    if (n.kind === "memory" || n.kind === "inbox" || n.kind === "template") { return scopeColor[n.scope] || KIND_COLORS[n.kind]; }
    return KIND_COLORS[n.kind] || "#cbd5e1";
  }

  // --- 투영: 이중 좌표 보간(morphT) → 회전(q) → 원근(ps, 2D에서 1) → 화면(cam) ---------------
  function resize() {
    var dpr = window.devicePixelRatio || 1;
    canvas.width = Math.floor(window.innerWidth * dpr);
    canvas.height = Math.floor(window.innerHeight * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    rebuildStars();
  }
  // 진짜 3D 원근 렌즈: 촘촘한 은하(worldR3)에 맞춘 초점 거리 — 앞의 별은 크게, 뒤의 별은 작게
  // (FOCAL 900은 옛 평면 원반용 하한 — 지금은 950 이상 · worldR3 × 1.45)
  function focalLen() { return Math.max(950, worldR3 * 1.45, FOCAL); }
  function projectWith(mt, q) {
    var qw = q[0], qx = q[1], qy = q[2], qz = q[3];
    var m00 = 1 - 2 * (qy * qy + qz * qz), m01 = 2 * (qx * qy - qw * qz), m02 = 2 * (qx * qz + qw * qy);
    var m10 = 2 * (qx * qy + qw * qz), m11 = 1 - 2 * (qx * qx + qz * qz), m12 = 2 * (qy * qz - qw * qx);
    var m20 = 2 * (qx * qz - qw * qy), m21 = 2 * (qy * qz + qw * qx), m22 = 1 - 2 * (qx * qx + qy * qy);
    var w = window.innerWidth, h = window.innerHeight;
    var focal = focalLen();
    var out = new Array(nodes.length);
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      // pos2d(x2, y2, 0) ↔ pos3d(x3, y3, z3) 선형 보간: mt = 1 은하, 0 평면 트리
      var nx = n.x2 + (n.x3 - n.x2) * mt, ny = n.y2 + (n.y3 - n.y2) * mt, nz = n.z3 * mt;
      var x = m00 * nx + m01 * ny + m02 * nz;
      var y = m10 * nx + m11 * ny + m12 * nz;
      var z = m20 * nx + m21 * ny + m22 * nz;
      var ze = Math.max(-focal * 0.7, z * mt);
      var ps = focal / (focal + ze);
      var px = x * ps, py = y * ps;
      out[i] = { x: w / 2 + (px - cam.x) * cam.k, y: h / 2 + (py - cam.y) * cam.k, px: px, py: py, ps: ps, z: ze, r: 0 };
    }
    return out;
  }
  function project() { proj = projectWith(state.morphT, state.q); }
  // 3D 깊이 투명도: 앞쪽 별은 1.0으로 빛나고 뒤쪽 별은 0.38까지 물러난다(2D에서는 항상 1)
  function depthAlpha(p) {
    if (state.morphT <= 0.01) { return 1; }
    var d = clamp(p.z / Math.max(1, worldR3), -1, 1);
    return 1 - clamp((d + 0.1) / 1.1, 0, 1) * 0.62;
  }

  // --- 카메라 조작: 커서 기준 확대 · 화면 맞춤 · 노드로 날아가기 ----------------------
  function viewInsets() {
    var w = window.innerWidth;
    var ins = { l: 0, r: 0, top: 64, bot: 44 };
    var hd = document.querySelector("header");
    if (hd && hd.offsetHeight) { ins.top = hd.offsetHeight + 6; }
    var lg = document.getElementById("legend");
    if (lg && lg.offsetWidth) { ins.l = lg.offsetWidth + 18; }
    var pn = document.getElementById("panel");
    if (pn && !pn.classList.contains("hidden") && pn.offsetWidth) { ins.r = pn.offsetWidth + 18; }
    if (w - ins.l - ins.r < 260) { ins.l = 0; ins.r = 0; }
    return ins;
  }
  function screenTarget(ins) {
    var w = window.innerWidth, h = window.innerHeight;
    return { x: ins.l + (w - ins.l - ins.r) / 2, y: ins.top + (h - ins.top - ins.bot) / 2 };
  }
  function setCam(target, animated, dur) {
    target.k = clamp(target.k, ZOOM_MIN, ZOOM_MAX);
    if (animated) {
      anim.cam = { from: { x: cam.x, y: cam.y, k: cam.k }, to: target, t0: nowMs(), dur: 420 };
      if (dur) { anim.cam.dur = dur; }
    } else {
      anim.cam = null;
      cam.x = target.x; cam.y = target.y; cam.k = target.k;
    }
  }
  // dest가 있으면 전환이 끝났을 때의 배치(목적지 morphT·회전)를 미리 투영해 그 화면에 맞춘다
  function fitVisible(animated, dest, dur) {
    var pr = dest ? projectWith(dest.mt, dest.q) : (project(), proj);
    var w = window.innerWidth, h = window.innerHeight;
    var minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity, cnt = 0;
    for (var i = 0; i < nodes.length; i++) {
      if (!visible(nodes[i])) { continue; }
      var p = pr[i];
      if (p.px < minX) { minX = p.px; } if (p.px > maxX) { maxX = p.px; }
      if (p.py < minY) { minY = p.py; } if (p.py > maxY) { maxY = p.py; }
      cnt++;
    }
    if (!cnt) { setCam({ x: 0, y: 0, k: 1 }, animated, dur); return; }
    var ins = viewInsets();
    var availW = Math.max(80, w - ins.l - ins.r - 48), availH = Math.max(80, h - ins.top - ins.bot - 48);
    var bw = Math.max(60, maxX - minX), bh = Math.max(60, maxY - minY);
    var k = clamp(Math.min(availW / bw, availH / bh), ZOOM_MIN, FIT_MAX);
    var st = screenTarget(ins);
    setCam({ x: (minX + maxX) / 2 - (st.x - w / 2) / k, y: (minY + maxY) / 2 - (st.y - h / 2) / k, k: k }, animated, dur);
  }
  function zoomAt(mx, my, factor) {
    var w = window.innerWidth, h = window.innerHeight;
    anim.cam = null;
    var nk = clamp(cam.k * factor, ZOOM_MIN, ZOOM_MAX);
    // 커서 아래 세계 좌표가 확대 전후로 그대로 머물도록 카메라 중심을 보정
    var wx = cam.x + (mx - w / 2) / cam.k, wy = cam.y + (my - h / 2) / cam.k;
    cam.k = nk;
    cam.x = wx - (mx - w / 2) / nk;
    cam.y = wy - (my - h / 2) / nk;
  }
  function zoomCenter(factor) {
    var base = anim.cam ? anim.cam.to : cam;
    var w = window.innerWidth, h = window.innerHeight;
    var st = screenTarget(viewInsets());
    var nk = clamp(base.k * factor, ZOOM_MIN, ZOOM_MAX);
    var wx = base.x + (st.x - w / 2) / base.k, wy = base.y + (st.y - h / 2) / base.k;
    setCam({ x: wx - (st.x - w / 2) / nk, y: wy - (st.y - h / 2) / nk, k: nk }, true);
  }
  function flyTo(i) {
    if (i < 0 || !nodes[i]) { return; }
    selectNode(i, true);
    project();
    var w = window.innerWidth, h = window.innerHeight;
    var p = proj[i];
    var k = clamp(Math.max(cam.k, 2.4), ZOOM_MIN, ZOOM_MAX);
    var st = screenTarget(viewInsets());
    setCam({ x: p.px - (st.x - w / 2) / k, y: p.py - (st.y - h / 2) / k, k: k }, true);
  }
  function setViewMode(mode) {
    if (mode !== "2d" && mode !== "3d") { return; }
    if (mode === state.viewMode && !anim.morph) { return; }
    var qFrom = state.q, qTo;
    if (mode === "2d") {
      if (!anim.morph) { state.q3 = state.q; }
      qTo = Q_IDENTITY.slice();
    } else {
      qTo = state.q3 || initQuat();
    }
    state.viewMode = mode;
    var mtTo = mode === "3d" ? 1 : 0;
    anim.morph = { from: state.morphT, to: mtTo, qFrom: qFrom, qTo: qTo, t0: nowMs(), dur: 400 };
    // 모프와 함께 카메라도 목적지 배치(3D 은하 ↔ 2D 트리) 전체가 꽉 차게 맞춰 간다
    fitVisible(true, { mt: mtTo, q: qTo }, 400);
    savePrefs();
    syncToggleButtons();
  }
  function stepAnimations() {
    var tnow = nowMs();
    if (anim.cam) {
      var a = anim.cam, e = easeOut(clamp((tnow - a.t0) / a.dur, 0, 1));
      cam.x = a.from.x + (a.to.x - a.from.x) * e;
      cam.y = a.from.y + (a.to.y - a.from.y) * e;
      cam.k = a.from.k * Math.pow(a.to.k / a.from.k, e);
      if (e >= 1) { cam.x = a.to.x; cam.y = a.to.y; cam.k = a.to.k; anim.cam = null; }
    }
    if (anim.morph) {
      var m = anim.morph, x = clamp((tnow - m.t0) / m.dur, 0, 1), em = easeInOut(x);
      state.morphT = m.from + (m.to - m.from) * em;
      state.q = qSlerp(m.qFrom, m.qTo, em);
      if (x >= 1) {
        state.morphT = m.to;
        state.q = m.qTo.slice();
        anim.morph = null;
        fitVisible(true);
      }
    }
  }

  // --- 스포트라이트: 선택·호버 노드 + 1단계 이웃만 선명하게 -----------------------------
  function computeSpot() {
    var focus = [];
    if (state.selected >= 0 && nodes[state.selected]) { focus.push(state.selected); }
    if (state.hover >= 0 && state.hover !== state.selected && nodes[state.hover]) { focus.push(state.hover); }
    var set = {}, core = {};
    focus.forEach(function (f) {
      set[f] = true; core[f] = true;
      adj[f].forEach(function (j) { set[j] = true; });
    });
    return { active: focus.length > 0, set: set, core: core };
  }
  var EDGE_STYLE = {
    constitution: { rgb: "253,224,71", a: 0.48, dash: [] },
    trigger: { rgb: "251,146,60", a: 0.42, dash: [4, 3] },
    toc: { rgb: "148,163,184", a: 0.32, dash: [], lrgb: "71,85,105", la: 0.30 },
    pair: { rgb: "167,139,250", a: 0.65, dash: [3, 3] },
    handoff: { rgb: "244,114,182", a: 0.35, dash: [] },
    wikilink: { rgb: "56,189,248", a: 0.32, dash: [], lrgb: "2,132,199", la: 0.40 }
  };

  // --- 이름표 충돌 방지: 화면 공간 격자 점유 목록 ------------------------------------
  var OCC_CELL = 80;
  function occNew() { return {}; }
  function occFits(occ, x, y, w, h) {
    var cx0 = Math.floor(x / OCC_CELL), cx1 = Math.floor((x + w) / OCC_CELL);
    var cy0 = Math.floor(y / OCC_CELL), cy1 = Math.floor((y + h) / OCC_CELL);
    for (var cx = cx0; cx <= cx1; cx++) {
      for (var cy = cy0; cy <= cy1; cy++) {
        var list = occ[cx + "," + cy];
        if (!list) { continue; }
        for (var i = 0; i < list.length; i++) {
          var b = list[i];
          if (x < b[0] + b[2] && x + w > b[0] && y < b[1] + b[3] && y + h > b[1]) { return false; }
        }
      }
    }
    return true;
  }
  function occAdd(occ, x, y, w, h) {
    var rect = [x, y, w, h];
    var cx0 = Math.floor(x / OCC_CELL), cx1 = Math.floor((x + w) / OCC_CELL);
    var cy0 = Math.floor(y / OCC_CELL), cy1 = Math.floor((y + h) / OCC_CELL);
    for (var cx = cx0; cx <= cx1; cx++) {
      for (var cy = cy0; cy <= cy1; cy++) {
        var key = cx + "," + cy;
        (occ[key] || (occ[key] = [])).push(rect);
      }
    }
  }
  function textW(n, txt, font) {
    var key = font + "|" + txt;
    if (!Object.prototype.hasOwnProperty.call(n._tw, key)) {
      ctx.font = font;
      n._tw[key] = ctx.measureText(txt).width;
    }
    return n._tw[key];
  }
  function pillRect(x, y, w, h, rad) {
    ctx.beginPath();
    ctx.moveTo(x + rad, y);
    ctx.lineTo(x + w - rad, y);
    ctx.arcTo(x + w, y, x + w, y + rad, rad);
    ctx.lineTo(x + w, y + h - rad);
    ctx.arcTo(x + w, y + h, x + w - rad, y + h, rad);
    ctx.lineTo(x + rad, y + h);
    ctx.arcTo(x, y + h, x, y + h - rad, rad);
    ctx.lineTo(x, y + rad);
    ctx.arcTo(x, y, x + rad, y, rad);
    ctx.closePath();
  }

  // --- 그리기 ------------------------------------------------------------------
  function nodeRadius(i, p) {
    var n = nodes[i];
    var mult = n.kind === "constitution" ? 2.1 : (n.kind === "hub" ? 1.8 : (n.kind === "trigger" ? 1.45 : 1));
    if (isTocHub(i)) { mult *= 1 + Math.min(1.2, Math.sqrt(tocChildren[i].length) * 0.14); }
    var zs = clamp(Math.sqrt(cam.k * p.ps), 0.55, 2.6);
    return Math.max(1.6, (2.2 + Math.min(n.deg, 12) * 0.3) * zs * 1.25) * mult;
  }
  function draw() {
    var w = window.innerWidth, h = window.innerHeight;
    var dark = themeIsDark();
    ctx.clearRect(0, 0, w, h);
    var mt3 = state.morphT;
    // 테마가 바뀌면 별하늘 캔버스를 즉시 새 테마로 다시 만든다(같은 시드 → 같은 별자리)
    if (starTheme !== (dark ? "dark" : "light")) { rebuildStars(); }
    if (starCanvas) {
      // 별하늘: 어두운 테마 3D 1.0 · 2D 0.65 / 밝은 테마 3D 0.85 · 2D 0.55 (2D는 이름표가 또렷하도록 낮춘다)
      ctx.globalAlpha = dark ? (0.65 + 0.35 * mt3) : (0.55 + 0.30 * mt3);
      ctx.drawImage(starCanvas, 0, 0, w, h);
      ctx.globalAlpha = 1;
    }
    project();
    var vis = new Array(nodes.length);
    for (var vi = 0; vi < nodes.length; vi++) {
      vis[vi] = visible(nodes[vi]);
      if (vis[vi]) { proj[vi].r = nodeRadius(vi, proj[vi]); }
    }
    var spot = computeSpot();

    // 연결선: 일반 → 강조(선택·호버에 닿은 선은 맨 위에 굵고 선명하게)
    var hotEdges = [];
    if (state.showEdges) {
      for (var ei = 0; ei < edges.length; ei++) {
        var e = edges[ei];
        if (!vis[e[0]] || !vis[e[1]]) { continue; }
        if ((e[2] === "toc" && !state.showToc) || (e[2] === "pair" && !state.showPair)) { continue; }
        if (spot.active && (spot.core[e[0]] || spot.core[e[1]])) { hotEdges.push(e); continue; }
        var pa = proj[e[0]], pb = proj[e[1]];
        if ((pa.x < -40 && pb.x < -40) || (pa.x > w + 40 && pb.x > w + 40) ||
            (pa.y < -40 && pb.y < -40) || (pa.y > h + 40 && pb.y > h + 40)) { continue; }
        var es = EDGE_STYLE[e[2]] || EDGE_STYLE.wikilink;
        var rgb = (!dark && es.lrgb) ? es.lrgb : es.rgb;
        var al = spot.active ? 0.04 : ((!dark && es.la) ? es.la : es.a);
        if (mt3 > 0.01) { al *= Math.min(depthAlpha(pa), depthAlpha(pb)); }
        ctx.lineWidth = e[2] === "constitution" ? 1.3 : 1;
        ctx.setLineDash(es.dash);
        ctx.strokeStyle = "rgba(" + rgb + "," + al + ")";
        ctx.beginPath(); ctx.moveTo(pa.x, pa.y); ctx.lineTo(pb.x, pb.y); ctx.stroke();
      }
      hotEdges.forEach(function (he) {
        var ha = proj[he[0]], hb = proj[he[1]];
        var hs = EDGE_STYLE[he[2]] || EDGE_STYLE.wikilink;
        ctx.setLineDash(hs.dash.length ? [5, 3] : []);
        ctx.lineWidth = he[2] === "pair" ? 1.9 : 2.2;
        ctx.strokeStyle = dark ? "rgba(248,250,252,1)" : "rgba(15,23,42,.95)";
        ctx.beginPath(); ctx.moveTo(ha.x, ha.y); ctx.lineTo(hb.x, hb.y); ctx.stroke();
      });
      ctx.setLineDash([]);
    }

    // 노드: 먼 것부터(3D 깊이), 2D에서는 중요 노드를 위로
    var orderIdx = [];
    for (var oi = 0; oi < nodes.length; oi++) { if (vis[oi]) { orderIdx.push(oi); } }
    orderIdx.sort(function (a, b) {
      return (proj[b].z - proj[a].z) || ((isTocHub(a) ? 1 : 0) - (isTocHub(b) ? 1 : 0)) || (nodes[a].deg - nodes[b].deg);
    });
    var alphaOf = new Array(nodes.length);
    var occ = occNew();
    orderIdx.forEach(function (i) {
      var n = nodes[i], p = proj[i], r = p.r;
      var baseA = !matches(n) ? 0.12 : (spot.active && !spot.set[i] ? 0.10 : 1);
      var focusNode = i === state.selected || i === state.hover;
      // 3D: 앞의 별은 또렷하게, 뒤의 별은 은은하게(선택·호버·스포트라이트 이웃은 깊이와 무관하게 선명)
      var alpha = (focusNode || (spot.active && spot.set[i])) ? baseA : baseA * depthAlpha(p);
      alphaOf[i] = alpha;
      if (p.x < -r - 30 || p.x > w + r + 30 || p.y < -r - 30 || p.y > h + r + 30) { return; }
      var col = colorOf(n);
      ctx.globalAlpha = alpha;
      if (dark && baseA === 1 && (focusNode || n.kind === "constitution" || n.deg >= 4 || isTocHub(i))) {
        // 다크 모드 후광: 길잡이별 · 선택/호버 · 목차 허브 · 연결 많은 별은 더 크고 부드럽게 빛난다
        var gr = r * (n.kind === "constitution" ? 4.8 : (i === state.selected ? 4.4 : (focusNode ? 3.8 : (isTocHub(i) ? 3.2 : 2.6))));
        var g = ctx.createRadialGradient(p.x, p.y, r * 0.2, p.x, p.y, gr);
        g.addColorStop(0, hexA(col, 0.9));
        g.addColorStop(0.38, hexA(col, n.kind === "constitution" || focusNode ? 0.36 : 0.24));
        g.addColorStop(1, hexA(col, 0));
        ctx.fillStyle = g;
        ctx.beginPath(); ctx.arc(p.x, p.y, gr, 0, TAU); ctx.fill();
      }
      ctx.fillStyle = col;
      if (n.kind === "trigger") {
        ctx.beginPath();
        ctx.moveTo(p.x, p.y - r * 1.15);
        ctx.lineTo(p.x + r * 1.15, p.y);
        ctx.lineTo(p.x, p.y + r * 1.15);
        ctx.lineTo(p.x - r * 1.15, p.y);
        ctx.closePath();
        ctx.fill();
      } else {
        ctx.beginPath(); ctx.arc(p.x, p.y, r, 0, TAU); ctx.fill();
      }
      if (n.kind === "constitution") {
        ctx.strokeStyle = dark ? "rgba(254,249,195,.85)" : "rgba(180,83,9,.85)";
        ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.arc(p.x, p.y, r + 4.5, 0, TAU); ctx.stroke();
      }
      // 목차 허브: 육각 후광 + 이중 링
      if (isTocHub(i)) {
        ctx.strokeStyle = col;
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        for (var hx = 0; hx < 6; hx++) {
          var ha2 = Math.PI / 6 + hx * Math.PI / 3, hr = r + 5.5;
          if (hx === 0) { ctx.moveTo(p.x + Math.cos(ha2) * hr, p.y + Math.sin(ha2) * hr); }
          else { ctx.lineTo(p.x + Math.cos(ha2) * hr, p.y + Math.sin(ha2) * hr); }
        }
        ctx.closePath(); ctx.stroke();
        ctx.beginPath(); ctx.arc(p.x, p.y, r + 2.2, 0, TAU); ctx.stroke();
      }
      if (focusNode) {
        ctx.strokeStyle = dark ? "#f8fafc" : "#0f172a"; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.arc(p.x, p.y, r + 3.5, 0, TAU); ctx.stroke();
      }
      // 접힌 목차 허브: +N 배지
      if (collapsedHubs[n.id] && isCollapsible(i) && !localActive()) {
        var btxt = "+" + tocDesc[i];
        ctx.font = "700 10px system-ui, sans-serif";
        var bw2 = ctx.measureText(btxt).width + 8;
        var bx = p.x - r - 3 - bw2, by = p.y - r - 11;
        ctx.fillStyle = dark ? "rgba(56,189,248,.92)" : "rgba(3,105,161,.92)";
        pillRect(bx, by, bw2, 13, 6); ctx.fill();
        occAdd(occ, bx, by, bw2, 13);
        ctx.fillStyle = dark ? "#071220" : "#ffffff";
        ctx.fillText(btxt, bx + 4, by + 10);
      }
      ctx.globalAlpha = 1;
    });

    // 출처 폴더별 성좌 라벨 (반투명 그룹명) — 먼저 점유 영역에 등록
    if (state.folderLabels) {
      var groups = {};
      for (var fi = 0; fi < nodes.length; fi++) {
        var fn = nodes[fi];
        if (!vis[fi] || !fn.source_root) { continue; }
        var fp = proj[fi];
        var gr2 = groups[fn.source_root];
        if (!gr2) { gr2 = { sx: 0, sy: 0, n: 0, minY: fp.y }; groups[fn.source_root] = gr2; }
        gr2.sx += fp.x; gr2.sy += fp.y; gr2.n++;
        if (fp.y < gr2.minY) { gr2.minY = fp.y; }
      }
      ctx.font = "600 11px system-ui, sans-serif";
      ctx.textAlign = "center";
      Object.keys(groups).forEach(function (sr) {
        var g2 = groups[sr];
        if (!g2 || g2.n < 1) { return; }
        var gx = g2.sx / g2.n;
        var gy = Math.max(76, Math.min(h - 48, g2.minY - 16));
        var lbl = "[" + cleanPointer(folderLabelOf(sr), 28) + "] " + g2.n;
        var tw = ctx.measureText(lbl).width + 12;
        // 접힘 배지·다른 그룹 라벨과 겹치면 한 칸 위로, 그래도 겹치면 생략
        if (!occFits(occ, gx - tw / 2, gy - 11, tw, 17)) { gy -= 20; }
        if (gy < 70 || !occFits(occ, gx - tw / 2, gy - 11, tw, 17)) { return; }
        occAdd(occ, gx - tw / 2, gy - 11, tw, 17);
        ctx.globalAlpha = spot.active ? 0.3 : 1;
        ctx.fillStyle = dark ? "rgba(15,23,42,.58)" : "rgba(255,255,255,.72)";
        ctx.fillRect(gx - tw / 2, gy - 11, tw, 17);
        ctx.strokeStyle = folderColor[sr] || "#94a3b8";
        ctx.globalAlpha = spot.active ? 0.2 : 0.55;
        ctx.lineWidth = 1;
        ctx.strokeRect(gx - tw / 2, gy - 11, tw, 17);
        ctx.globalAlpha = spot.active ? 0.3 : 0.9;
        ctx.fillStyle = dark ? "#e2e8f0" : "#0f172a";
        ctx.fillText(lbl, gx, gy + 1);
      });
      ctx.textAlign = "start";
      ctx.globalAlpha = 1;
    }
    drawLabels(orderIdx, alphaOf, spot, occ, dark, w, h);
    updateZoomIndicator();
  }

  // 의미 기반 확대(LOD): 우선순위 순서로 겹치지 않는 이름표만 그린다
  function drawLabels(orderIdx, alphaOf, spot, occ, dark, w, h) {
    var cands = [];
    orderIdx.forEach(function (i) {
      var n = nodes[i], p = proj[i];
      if (p.x < -20 || p.x > w + 20 || p.y < 40 || p.y > h + 10) { return; }
      var focusNode = i === state.selected || i === state.hover;
      var pri;
      if (focusNode) { pri = 0; }
      else if (spot.active && spot.set[i]) { pri = 1; }
      else if (n.kind === "constitution") { pri = 2; }
      else if (isTocHub(i)) { pri = 3; }
      else if (n.kind === "trigger" || n.kind === "hub") { pri = 4; }
      else if (state.query && matches(n)) { pri = 5; }
      else { pri = 6; }
      if (!state.labels && pri > 0) { return; }
      if (spot.active && !spot.set[i] && pri > 3) { return; }
      if (state.query && !matches(n) && pri > 1) { return; }
      var eff = cam.k * p.ps;
      if (pri === 6) {
        if (eff < 0.75) { return; }
        if (eff < 1.8 && !(n.deg >= 2 || n.lead)) { return; }
      }
      cands.push({ i: i, pri: pri });
    });
    cands.sort(function (a, b) { return (a.pri - b.pri) || (nodes[b.i].deg - nodes[a.i].deg) || (a.i - b.i); });
    var drawn = 0;
    for (var c = 0; c < cands.length && drawn < 420; c++) {
      var i = cands[c].i, pri = cands[c].pri, n = nodes[i], p = proj[i];
      var txt = n._lbl;
      if (isTocHub(i)) { txt += " (" + tocChildren[i].length + ")"; }
      var font = pri === 0 ? "600 12.5px system-ui, sans-serif" :
        (n.kind === "constitution" ? "bold 12px system-ui, sans-serif" :
          (pri <= 3 ? "600 11.5px system-ui, sans-serif" : "11px system-ui, sans-serif"));
      var tw = textW(n, txt, font);
      var lx = p.x + p.r + 6, ly = p.y - 8, lw = tw + 8, lh = 16;
      if (lx + lw > w - 4 && p.x - p.r - 6 - lw > 4) { lx = p.x - p.r - 6 - lw; }
      if (pri > 0 && !occFits(occ, lx, ly, lw, lh)) { continue; }
      occAdd(occ, lx, ly, lw, lh);
      drawn++;
      var dimmed = spot.active && !spot.set[i];
      ctx.globalAlpha = dimmed ? 0.35 : (alphaOf[i] < 0.5 && pri > 1 ? 0.5 : 1);
      if (pri <= 3) {
        ctx.fillStyle = dark ? "rgba(15,23,42,.72)" : "rgba(255,255,255,.82)";
        pillRect(lx, ly, lw, lh, 7); ctx.fill();
      }
      ctx.font = font;
      ctx.fillStyle = dark ? "rgba(241,245,249,.96)" : "rgba(15,23,42,.94)";
      ctx.fillText(txt, lx + 4, ly + 12);
    }
    ctx.globalAlpha = 1;
  }
  function updateZoomIndicator() {
    if (Math.abs(cam.k - lastZoomShown) < 0.005) { return; }
    lastZoomShown = cam.k;
    var zi = document.getElementById("zoom-ind");
    if (zi) { zi.textContent = fmt("zoom_level", { k: cam.k.toFixed(2) }); }
  }
  function loop() {
    stepAnimations();
    if (state.rotate && state.viewMode === "3d" && !anim.morph && !anim.cam && !state.drag && !pinch && state.selected < 0) {
      // 은하의 세로축(객체 y축) 기준으로 천천히 돌린다(객체 좌표계 회전 → 기울기 유지)
      state.q = qNorm(qMul(state.q, qAxis(0, 1, 0, 0.0012)));
    }
    draw();
    window.requestAnimationFrame(loop);
  }
  function pick(mx, my) {
    var best = -1, bd = Infinity;
    for (var i = 0; i < proj.length; i++) {
      if (!visible(nodes[i])) { continue; }
      var lim = Math.max(10, (proj[i].r || 3) + 5);
      var dx = proj[i].x - mx, dy = proj[i].y - my, d = dx * dx + dy * dy;
      if (d < lim * lim && d < bd) { bd = d; best = i; }
    }
    return best;
  }
  function selectNode(i, noRefit) {
    state.selected = (i >= 0 && nodes[i]) ? i : -1;
    showPanel(state.selected);
    syncToggleButtons();
    if (state.localOnly && !noRefit) { fitVisible(true); }
  }

  // --- 안전한 DOM 기반 마크다운 렌더링(HTML 문자열 주입 0 · CSP 완벽 준수) -----------
  function appendInline(parent, text) {
    var rx = /(\[\[([^\[\]\r\n|#]+)(?:[^\[\]\r\n]*)?\]\]|`([^`\r\n]+)`|\*\*([^*\r\n]+)\*\*)/g;
    var last = 0, m;
    while ((m = rx.exec(text)) !== null) {
      if (m.index > last) { parent.appendChild(document.createTextNode(text.slice(last, m.index))); }
      if (m[2] !== undefined) {
        var key = m[2].trim().toLowerCase();
        if (Object.prototype.hasOwnProperty.call(byStem, key)) {
          var targetIdx = byStem[key];
          var btn = el("button", "wlink", m[2].trim());
          btn.type = "button";
          btn.addEventListener("click", (function (ti) {
            return function () { selectNode(ti); };
          })(targetIdx));
          parent.appendChild(btn);
        } else {
          parent.appendChild(el("span", "wlink-dead", "[[" + m[2].trim() + "]]"));
        }
      } else if (m[3] !== undefined) {
        parent.appendChild(el("code", null, m[3]));
      } else if (m[4] !== undefined) {
        parent.appendChild(el("strong", null, m[4]));
      }
      last = rx.lastIndex;
    }
    if (last < text.length) { parent.appendChild(document.createTextNode(text.slice(last))); }
  }

  function renderMarkdownSafe(text) {
    var box = el("div", "md-view");
    var lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
    var i = 0;
    while (i < lines.length) {
      var ln = lines[i];
      var fm = /^\s*(`{3,}|~{3,})/.exec(ln);
      if (fm) {
        var fence = fm[1][0], codeLines = [];
        i++;
        while (i < lines.length && !new RegExp("^\\s*" + fence + "{3,}").test(lines[i])) {
          codeLines.push(lines[i]); i++;
        }
        if (i < lines.length) { i++; }
        var pre = el("pre"), code = el("code", null, codeLines.join("\n"));
        pre.appendChild(code); box.appendChild(pre);
        continue;
      }
      var hm = /^(#{1,4})\s+(.+?)\s*#*$/.exec(ln);
      if (hm) {
        var h = el("h" + Math.min(6, hm[1].length + 2), "md-h");
        appendInline(h, hm[2]); box.appendChild(h); i++; continue;
      }
      if (/^\s*\|.+\|\s*$/.test(ln) && i + 1 < lines.length && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
        var tbl = el("table", "md-tbl");
        var parseRow = function (s) { return s.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(function (c) { return c.trim(); }); };
        var thead = el("thead"), trh = el("tr");
        parseRow(ln).forEach(function (c) { var th = el("th"); appendInline(th, c); trh.appendChild(th); });
        thead.appendChild(trh); tbl.appendChild(thead);
        var tbody = el("tbody");
        i += 2;
        while (i < lines.length && /^\s*\|.+\|\s*$/.test(lines[i])) {
          var tr = el("tr");
          parseRow(lines[i]).forEach(function (c) { var td = el("td"); appendInline(td, c); tr.appendChild(td); });
          tbody.appendChild(tr); i++;
        }
        tbl.appendChild(tbody); box.appendChild(tbl); continue;
      }
      if (/^\s*[-*+]\s+/.test(ln)) {
        var ul = el("ul", "md-list");
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          var li = el("li"); appendInline(li, lines[i].replace(/^\s*[-*+]\s+/, "")); ul.appendChild(li); i++;
        }
        box.appendChild(ul); continue;
      }
      if (/^\s*\d+\.\s+/.test(ln)) {
        var ol = el("ol", "md-list");
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          var oli = el("li"); appendInline(oli, lines[i].replace(/^\s*\d+\.\s+/, "")); ol.appendChild(oli); i++;
        }
        box.appendChild(ol); continue;
      }
      if (!ln.trim()) { i++; continue; }
      var p = el("p", "md-p");
      appendInline(p, ln); box.appendChild(p); i++;
    }
    return box;
  }

  // --- 패널 ----------------------------------------------------------------------
  function aiCommand(n) {
    // 본문·제목은 절대 넣지 않는다: 노드 ID / 상대경로 포인터 + 열람 요청만
    return fmt("copy_ai_template", {
      id: cleanPointer(n.id, 200), path: cleanPointer(n.path, 200), tool: (META.tool_prefix || "arodam_") + "read"
    });
  }
  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.top = "-1000px";
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (_e) { ok = false; }
    document.body.removeChild(ta);
    return ok;
  }
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).then(function () { return true; }, function () { return fallbackCopy(text); });
    }
    return Promise.resolve(fallbackCopy(text));
  }
  function addField(dl, key, val) {
    if (val === undefined || val === null || val === "" || (Array.isArray(val) && !val.length)) { return; }
    dl.appendChild(el("dt", null, t(key)));
    dl.appendChild(el("dd", null, Array.isArray(val) ? val.join(", ") : val));
  }
  function showPanel(i) {
    var panel = document.getElementById("panel");
    while (panel.firstChild) { panel.removeChild(panel.firstChild); }
    // 선택이 없으면 패널을 접어 별자리 화면을 넓게 쓴다(비활성 브레인 경고는 항상 표시)
    panel.classList.toggle("hidden", (i < 0 || !nodes[i]) && !META.brain_isolated);
    if (META.brain_isolated) {
      panel.appendChild(el("p", "warn", t("brain_isolated_note")));
    }
    if (i < 0 || !nodes[i]) {
      panel.appendChild(el("p", null, t("panel_empty")));
      return;
    }
    var n = nodes[i];
    var close = el("button", null, t("panel_close"));
    close.addEventListener("click", function () { selectNode(-1); });
    panel.appendChild(close);
    panel.appendChild(el("h2", null, n.title || n.path));
    // 목차 허브: 하위 접기/펼치기
    if (isCollapsible(i)) {
      var folded = !!collapsedHubs[n.id];
      var fold = el("button", "fold-btn", fmt(folded ? "expand_n" : "collapse_n", { n: tocDesc[i] }));
      fold.type = "button";
      fold.addEventListener("click", function () { toggleCollapse(i); });
      panel.appendChild(fold);
    }
    // 최상단 [출처 폴더] 상대경로 배지
    if (n.source_root || n.path) {
      var pb = el("div", "path-badge");
      pb.appendChild(el("span", "src-pill", folderLabelOf(n.source_root || "")));
      pb.appendChild(el("span", "rel-txt", n.path || ""));
      panel.appendChild(pb);
    }
    if (n.readonly_core) {
      panel.appendChild(el("p", "core-badge", t("constitution_readonly_badge")));
    }
    var dl = el("dl");
    addField(dl, "field_id", n.id);
    addField(dl, "field_source_root", isLocalRoot(n.source_root) ? n.source_root : folderNameOf(n.source_root || ""));
    addField(dl, "field_folder_path", n.folder_path);
    addField(dl, "field_path", n.path);
    addField(dl, "field_kind", t("kind_" + n.kind));
    addField(dl, "field_scope", n.scope);
    addField(dl, "field_type", n.type ? t("type_" + n.type) : "");
    addField(dl, "field_status", n.status ? t("status_" + n.status) : "");
    addField(dl, "field_canonical_ref", n.canonical_ref);
    addField(dl, "field_tags", n.tags);
    addField(dl, "field_updated", n.updated);
    addField(dl, "field_created", localTime(n.created));
    addField(dl, "field_device", n.device);
    addField(dl, "field_provenance", n.provenance ? t("provenance_" + n.provenance) : "");
    if (isTocHub(i)) {
      addField(dl, "toc_children", fmt("toc_children_value", { n: tocChildren[i].length, d: tocDesc[i] }));
    }
    var nbIndices = adj[i] ? adj[i].slice() : [];
    addField(dl, "neighbors", nbIndices.length ? fmt("count_suffix", { n: nbIndices.length }) : t("neighbors_none"));
    panel.appendChild(dl);
    if (n.provenance === "external_doc") { panel.appendChild(el("p", "warn", t("warning_external"))); }
    if (n.hidden_text) { panel.appendChild(el("p", "warn", t("warning_hidden_text"))); }
    var btn = el("button", null, t("copy_ai"));
    var status = el("p", "sr");
    status.setAttribute("aria-live", "polite");
    btn.addEventListener("click", function () {
      var text = aiCommand(n);
      copyText(text).then(function (ok) {
        status.className = "";
        status.textContent = ok ? t("copy_ai_done") : t("copy_ai_failed");
        if (!ok) {
          var ta = el("textarea");
          ta.value = text;
          ta.setAttribute("readonly", "");
          panel.appendChild(el("p", "warn", t("copy_fallback_hint")));
          panel.appendChild(ta);
          ta.select();
        }
      });
    });
    panel.appendChild(btn);
    panel.appendChild(status);
    if (nbIndices.length) {
      var nbWrap = el("div", "neighbors");
      nbWrap.appendChild(el("h3", null, t("neighbors_list")));
      var chipBox = el("div", "nb-chips");
      nbIndices.slice(0, 24).forEach(function (oi) {
        var on = nodes[oi];
        var chip = el("button", "nb-chip", cleanPointer(on.title || on.path, 36));
        chip.type = "button";
        chip.addEventListener("click", function () { selectNode(oi); });
        chipBox.appendChild(chip);
      });
      nbWrap.appendChild(chipBox);
      panel.appendChild(nbWrap);
    }
    if (META.no_body) {
      panel.appendChild(el("p", "warn", t("no_body_mode")));
    } else {
      if (n.desc) { panel.appendChild(el("p", null, n.desc)); }
      if (n.excerpt) {
        var ex = el("div", "excerpt");
        ex.appendChild(renderMarkdownSafe(n.excerpt));
        panel.appendChild(ex);
      }
    }
  }

  // --- 범례(출처 폴더 · 스코프 · 종류)·통계·문구 ----------------------------------
  function renderLegend() {
    var box = document.getElementById("legend");
    while (box.firstChild) { box.removeChild(box.firstChild); }
    var folderCounts = {};
    var kindCounts = {};
    nodes.forEach(function (n) {
      if (n.source_root) { folderCounts[n.source_root] = (folderCounts[n.source_root] || 0) + 1; }
      kindCounts[n.kind] = (kindCounts[n.kind] || 0) + 1;
    });
    var sections = folderSections(Object.keys(folderCounts));
    var roots = sections.brain.concat(sections.local);
    function folderRow(sr) {
      var row = el("div", "row" + (hiddenFolders[sr] ? " off" : "") + (isLocalRoot(sr) ? " local" : ""));
      var dot = el("span", "dot"); dot.style.background = folderColor[sr] || "#94a3b8";
      row.appendChild(dot);
      var lbl = el("span", "lbl", folderNameOf(sr));
      lbl.title = sr;
      row.appendChild(lbl);
      if (isLocalRoot(sr)) {
        var pill = el("span", "ro-pill", t("folder_local_badge"));
        pill.title = t("folder_local_badge_tip");
        row.appendChild(pill);
      }
      row.appendChild(el("span", "cnt", String(folderCounts[sr])));
      row.addEventListener("click", function () {
        hiddenFolders[sr] = !hiddenFolders[sr];
        recomputeQuery();
        savePrefs();
        renderLegend();
      });
      row.addEventListener("dblclick", function () {
        var alreadySolo = roots.every(function (k) { return k === sr ? !hiddenFolders[k] : !!hiddenFolders[k]; });
        roots.forEach(function (k) { hiddenFolders[k] = alreadySolo ? false : (k !== sr); });
        recomputeQuery();
        savePrefs();
        renderLegend();
        fitVisible(true);
      });
      box.appendChild(row);
    }
    if (sections.brain.length) {
      box.appendChild(el("h3", "sec-head", t("legend_brain_folders")));
      sections.brain.forEach(folderRow);
    }
    if (sections.local.length) {
      var head = el("h3", "sec-head");
      head.appendChild(el("span", null, t("legend_local_folders")));
      if (sections.local.length >= 2) {
        var anyShown = sections.local.some(function (k) { return !hiddenFolders[k]; });
        var tog = el("button", "sec-toggle", t(anyShown ? "legend_local_hide_all" : "legend_local_show_all"));
        tog.type = "button";
        tog.id = "btn-local-folders-all";
        tog.title = t("legend_local_toggle_tip");
        tog.addEventListener("click", function (ev) {
          if (ev && ev.stopPropagation) { ev.stopPropagation(); }
          sections.local.forEach(function (k) { hiddenFolders[k] = anyShown; });
          recomputeQuery();
          savePrefs();
          renderLegend();
        });
        head.appendChild(tog);
      }
      box.appendChild(head);
      sections.local.forEach(folderRow);
    }
    box.appendChild(el("h3", null, t("legend_scopes")));
    (META.scopes || []).forEach(function (s) {
      var row = el("div", "row" + (hiddenKinds["scope:" + s.id] ? " off" : ""));
      var dot = el("span", "dot"); dot.style.background = s.color;
      row.appendChild(dot); row.appendChild(el("span", "lbl", s.label));
      row.addEventListener("click", function () {
        hiddenKinds["scope:" + s.id] = !hiddenKinds["scope:" + s.id];
        recomputeQuery();
        savePrefs();
        renderLegend();
      });
      box.appendChild(row);
    });
    box.appendChild(el("h3", null, t("legend_kinds")));
    ["constitution", "trigger", "memory", "template", "inbox", "handoff", "manual"].forEach(function (k) {
      if ((k === "constitution" || k === "trigger") && !kindCounts[k]) { return; }
      var row = el("div", "row" + (hiddenKinds[k] ? " off" : ""));
      var dot = el("span", "dot"); dot.style.background = KIND_COLORS[k];
      row.appendChild(dot);
      row.appendChild(el("span", "lbl", t("kind_" + k)));
      row.appendChild(el("span", "cnt", String(kindCounts[k] || 0)));
      row.addEventListener("click", function () {
        hiddenKinds[k] = !hiddenKinds[k];
        recomputeQuery();
        savePrefs();
        renderLegend();
      });
      box.appendChild(row);
    });
  }
  function renderStats(meta) {
    var docs = nodes.filter(function (n) { return n.kind === "manual"; }).length;
    var hand = nodes.filter(function (n) { return n.kind === "handoff"; }).length;
    var cores = nodes.filter(function (n) { return n.kind === "constitution"; }).length;
    var trigs = nodes.filter(function (n) { return n.kind === "trigger"; }).length;
    document.getElementById("stats").textContent = fmt("stats_line", {
      nodes: nodes.length, edges: edges.length, cores: cores, triggers: trigs,
      docs: docs, handoffs: hand, time: localTime(meta.generated_at)
    });
  }
  // 버전 표시는 그래프 meta.version에서만 읽는다(HTML·JS에 버전 문자열을 박지 않는다)
  function renderVersion() {
    var ver = String(META.version || "");
    var pill = document.getElementById("ver-pill");
    var brand = document.getElementById("brand");
    if (pill) { pill.textContent = ver ? fmt("version_pill", { version: ver }) : ""; pill.classList.toggle("hidden", !ver); }
    if (brand) { brand.textContent = ver ? fmt("footer_brand", { version: ver }) : "Arodam"; }
  }
  function syncToggleButtons() {
    var bE = document.getElementById("btn-edges");
    var bL = document.getElementById("btn-labels");
    var bF = document.getElementById("btn-folder-labels");
    if (bE) { bE.classList.toggle("active", state.showEdges); }
    var bT = document.getElementById("btn-toc");
    var bP = document.getElementById("btn-pair");
    if (bT) { bT.classList.toggle("active", state.showToc); }
    if (bP) { bP.classList.toggle("active", state.showPair); }
    if (bL) { bL.classList.toggle("active", state.labels); }
    if (bF) { bF.classList.toggle("active", state.folderLabels); }
    var bV = document.getElementById("btn-view-mode");
    if (bV) { bV.textContent = state.viewMode === "3d" ? t("view_to_2d") : t("view_to_3d"); }
    var bLo = document.getElementById("btn-local");
    if (bLo) { bLo.classList.toggle("active", state.localOnly); }
    var bC = document.getElementById("btn-collapse-big");
    if (bC) {
      var bigs = bigHubs();
      bC.classList.toggle("active", bigs.length > 0 && bigs.every(function (i) { return !!collapsedHubs[nodes[i].id]; }));
    }
    var bR = document.getElementById("btn-rotate");
    if (bR) {
      bR.textContent = state.rotate ? t("rotate_on") : t("rotate_off");
      bR.disabled = state.viewMode === "2d";
    }
    var bLaunch = document.getElementById("btn-open-launcher");
    if (bLaunch) { bLaunch.classList.toggle("hidden", !(META.live && META.launch_token)); }
  }
  function applyI18n() {
    document.documentElement.setAttribute("lang", lang);
    document.title = t("app_title");
    Array.prototype.forEach.call(document.querySelectorAll("[data-i18n]"), function (e) { e.textContent = t(e.getAttribute("data-i18n")); });
    Array.prototype.forEach.call(document.querySelectorAll("[data-i18n-ph]"), function (e) { e.setAttribute("placeholder", t(e.getAttribute("data-i18n-ph"))); });
    Array.prototype.forEach.call(document.querySelectorAll("[data-i18n-aria]"), function (e) { e.setAttribute("aria-label", t(e.getAttribute("data-i18n-aria"))); });
    Array.prototype.forEach.call(document.querySelectorAll("[data-i18n-title]"), function (e) { e.setAttribute("title", t(e.getAttribute("data-i18n-title"))); });
    document.getElementById("live").textContent = META.live ? t("live_on") : t("live_off");
    lastZoomShown = -1;
    renderVersion();
    syncToggleButtons();
    renderLegend();
    renderStats(META);
    showPanel(state.selected);
  }
  function toggleLocal() {
    state.localOnly = !state.localOnly;
    if (state.localOnly && state.selected < 0) { showToast(t("local_view_need_sel")); }
    savePrefs();
    syncToggleButtons();
    fitVisible(true);
  }
  function toggleCollapseBig() {
    var bigs = bigHubs();
    if (!bigs.length) { showToast(t("collapse_big_none")); return; }
    var allFolded = bigs.every(function (i) { return !!collapsedHubs[nodes[i].id]; });
    bigs.forEach(function (i) {
      if (allFolded) { delete collapsedHubs[nodes[i].id]; } else { collapsedHubs[nodes[i].id] = true; }
    });
    recomputeCollapse();
    savePrefs();
    syncToggleButtons();
    showPanel(state.selected);
    fitVisible(true);
  }

  // --- 이벤트 (PointerEvent 통합) ----------------------------------------------------
  // 3D: 왼쪽 드래그 360° 회전 · 우클릭/Shift+드래그 팬 / 2D: 왼쪽 드래그 팬(지도·CAD처럼) · 터치 핀치 확대
  canvas.addEventListener("contextmenu", function (ev) { ev.preventDefault(); });
  canvas.addEventListener("pointerdown", function (ev) {
    pointers[ev.pointerId] = { x: ev.clientX, y: ev.clientY };
    anim.cam = null;
    state.hover = -1;
    var ids = Object.keys(pointers);
    if (ids.length === 2) {
      var a = pointers[ids[0]], b = pointers[ids[1]];
      pinch = { dist: Math.hypot(a.x - b.x, a.y - b.y) || 1, mx: (a.x + b.x) / 2, my: (a.y + b.y) / 2 };
      state.drag = null;
      return;
    }
    var panMode = state.viewMode === "2d" || ev.button === 2 || ev.button === 1 || ev.shiftKey;
    state.drag = {
      x: ev.clientX, y: ev.clientY, sx: ev.clientX, sy: ev.clientY, moved: false,
      mode: panMode ? "pan" : "rotate", id: ev.pointerId, button: ev.button, shift: ev.shiftKey
    };
  });
  window.addEventListener("pointerup", function (ev) {
    delete pointers[ev.pointerId];
    if (Object.keys(pointers).length < 2) { pinch = null; }
    if (state.drag && state.drag.id === ev.pointerId) {
      var d = state.drag;
      state.drag = null;
      if (!d.moved && d.button === 0) {
        var hit = pick(ev.clientX, ev.clientY);
        if (d.shift && hit >= 0 && isCollapsible(hit)) { toggleCollapse(hit); }
        else { selectNode(hit); }
      }
    }
  });
  window.addEventListener("pointercancel", function (ev) {
    delete pointers[ev.pointerId];
    if (Object.keys(pointers).length < 2) { pinch = null; }
    if (state.drag && state.drag.id === ev.pointerId) { state.drag = null; }
  });
  canvas.addEventListener("pointerleave", function () {
    if (!state.drag) { state.hover = -1; document.getElementById("tip").style.display = "none"; }
  });
  window.addEventListener("pointermove", function (ev) {
    var tip = document.getElementById("tip");
    if (Object.prototype.hasOwnProperty.call(pointers, ev.pointerId)) {
      pointers[ev.pointerId] = { x: ev.clientX, y: ev.clientY };
    }
    var ids = Object.keys(pointers);
    if (ids.length === 2 && pinch) {
      var a = pointers[ids[0]], b = pointers[ids[1]];
      var dist = Math.hypot(a.x - b.x, a.y - b.y) || 1;
      var mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
      cam.x -= (mx - pinch.mx) / cam.k;
      cam.y -= (my - pinch.my) / cam.k;
      zoomAt(mx, my, dist / pinch.dist);
      pinch = { dist: dist, mx: mx, my: my };
      tip.style.display = "none";
      return;
    }
    if (state.drag && state.drag.id === ev.pointerId) {
      var dx = ev.clientX - state.drag.x, dy = ev.clientY - state.drag.y;
      if (Math.abs(ev.clientX - state.drag.sx) + Math.abs(ev.clientY - state.drag.sy) > 4) { state.drag.moved = true; }
      if (state.drag.moved) {
        if (state.drag.mode === "pan") {
          cam.x -= dx / cam.k;
          cam.y -= dy / cam.k;
        } else if (state.viewMode === "3d" && !anim.morph) {
          state.q = trackballRotate(state.q, dx, dy);
        }
      }
      state.drag.x = ev.clientX; state.drag.y = ev.clientY;
      tip.style.display = "none";
      return;
    }
    if (ev.target !== canvas) { return; }
    state.hover = pick(ev.clientX, ev.clientY);
    if (state.hover >= 0) {
      var hn = nodes[state.hover];
      var srcTag = hn.source_root ? "[" + cleanPointer(folderLabelOf(hn.source_root), 24) + "] " : "";
      var extra = isTocHub(state.hover) ? "\n" + fmt("toc_children_value", { n: tocChildren[state.hover].length, d: tocDesc[state.hover] }) : "";
      tip.textContent = srcTag + cleanPointer(hn.title || hn.path, 72) + (hn.path ? "\n" + cleanPointer(hn.path, 90) : "") + extra;
      tip.style.left = (ev.clientX + 12) + "px"; tip.style.top = (ev.clientY + 12) + "px"; tip.style.display = "block";
    } else { tip.style.display = "none"; }
  });
  canvas.addEventListener("dblclick", function (ev) {
    var hit = pick(ev.clientX, ev.clientY);
    if (hit >= 0) { flyTo(hit); }
  });
  canvas.addEventListener("wheel", function (ev) {
    ev.preventDefault();
    var dy = ev.deltaY * (ev.deltaMode === 1 ? 16 : (ev.deltaMode === 2 ? 400 : 1));
    zoomAt(ev.clientX, ev.clientY, Math.exp(clamp(-dy * 0.0015, -0.5, 0.5)));
  }, { passive: false });
  var qInput = document.getElementById("q");
  qInput.addEventListener("input", function (ev) {
    state.query = ev.target.value.trim();
    recomputeQuery();
  });
  qInput.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") {
      if (qInput.value || state.query) {
        ev.preventDefault();
        qInput.value = "";
        state.query = "";
        recomputeQuery();
      }
      qInput.blur();
      return;
    }
    if (ev.key === "Enter" && state.query) {
      ev.preventDefault();
      if (!queryHits.length) { recomputeQuery(); }
      if (!queryHits.length) { showToast(t("no_results")); return; }
      if (ev.shiftKey) {
        queryCursor = queryCursor <= 0 ? (queryHits.length - 1) : (queryCursor - 1);
      } else {
        queryCursor = (queryCursor + 1) % queryHits.length;
      }
      var targetIdx = queryHits[queryCursor];
      flyTo(targetIdx);
      showToast(fmt("search_jump", {
        cur: queryCursor + 1,
        total: queryHits.length,
        title: cleanPointer(nodes[targetIdx].title || nodes[targetIdx].path, 36)
      }));
    }
  });
  document.getElementById("btn-lang").addEventListener("click", function () { lang = lang === "ko" ? "en" : "ko"; savePrefs(); applyI18n(); });
  document.getElementById("btn-theme").addEventListener("click", function () {
    var root = document.documentElement;
    root.setAttribute("data-theme", root.getAttribute("data-theme") === "light" ? "dark" : "light");
    savePrefs();
  });
  document.getElementById("btn-view-mode").addEventListener("click", function () { setViewMode(state.viewMode === "3d" ? "2d" : "3d"); });
  document.getElementById("btn-fit").addEventListener("click", function () { fitVisible(true); });
  document.getElementById("btn-local").addEventListener("click", toggleLocal);
  document.getElementById("btn-collapse-big").addEventListener("click", toggleCollapseBig);
  document.getElementById("btn-rotate").addEventListener("click", function () { state.rotate = !state.rotate; savePrefs(); syncToggleButtons(); });
  document.getElementById("btn-edges").addEventListener("click", function () { state.showEdges = !state.showEdges; savePrefs(); syncToggleButtons(); });
  document.getElementById("btn-toc").addEventListener("click", function () { state.showToc = !state.showToc; savePrefs(); syncToggleButtons(); });
  document.getElementById("btn-pair").addEventListener("click", function () { state.showPair = !state.showPair; savePrefs(); syncToggleButtons(); });
  document.getElementById("btn-labels").addEventListener("click", function () { state.labels = !state.labels; savePrefs(); syncToggleButtons(); });
  document.getElementById("btn-folder-labels").addEventListener("click", function () { state.folderLabels = !state.folderLabels; savePrefs(); syncToggleButtons(); });
  document.getElementById("btn-reset").addEventListener("click", function () {
    if (state.viewMode === "3d" && !anim.morph) { state.q = initQuat(); }
    fitVisible(true);
  });
  document.getElementById("btn-reset-prefs").addEventListener("click", resetPrefs);
  var btnOpenLauncher = document.getElementById("btn-open-launcher");
  if (btnOpenLauncher) {
    btnOpenLauncher.addEventListener("click", function () {
      if (!META.live || !META.launch_token || !window.fetch) { return; }
      btnOpenLauncher.disabled = true;
      window.fetch("/open-launcher", {
        method: "POST",
        cache: "no-store",
        credentials: "same-origin",
        headers: { "X-Arodam-Token": String(META.launch_token) }
      }).then(function (r) {
        if (r.status === 204 || r.ok) { showToast(t(META.brain_isolated ? "open_launcher_isolated_done" : "open_launcher_done")); }
        else if (r.status === 429) { showToast(t("open_launcher_busy")); }
        else { showToast(t("open_launcher_error")); }
      }, function () {
        showToast(t("open_launcher_error"));
      }).then(function () {
        window.setTimeout(function () { btnOpenLauncher.disabled = false; }, 1200);
      });
    });
  }
  document.getElementById("btn-help").addEventListener("click", function () { document.getElementById("help").classList.toggle("hidden"); });
  document.getElementById("btn-help-close").addEventListener("click", function () { document.getElementById("help").classList.add("hidden"); });
  document.getElementById("brain-sel").addEventListener("change", function (ev) {
    var chosen = ev.target.value;
    if (!META.live) {
      showToast(t("brain_static_hint"));
      ev.target.value = currentProfile;
      return;
    }
    currentProfile = chosen;
    lastEtag = "";
    state.selected = -1;
    firstFitDone = false;
    nodes = [];
    edges = [];
    poll(true);
  });
  window.addEventListener("keydown", function (ev) {
    if (ev.target && (ev.target.tagName === "INPUT" || ev.target.tagName === "SELECT" || ev.target.tagName === "TEXTAREA")) { return; }
    if (ev.ctrlKey || ev.metaKey || ev.altKey) { return; }
    var k = ev.key;
    if (k === "Escape") { selectNode(-1); document.getElementById("help").classList.add("hidden"); }
    else if (k === "r" || k === "R") { state.rotate = !state.rotate; savePrefs(); syncToggleButtons(); }
    else if (k === "+" || k === "=") { zoomCenter(1.25); }
    else if (k === "-" || k === "_") { zoomCenter(0.8); }
    else if (k === "f" || k === "F") { fitVisible(true); }
    else if (k === "3") { setViewMode(state.viewMode === "3d" ? "2d" : "3d"); }
    else if (k === "l" || k === "L") { toggleLocal(); }
  });
  window.addEventListener("resize", resize);

  // --- 헤더·푸터 실제 높이 → --hdr-h / --ftr-h (줄바꿈돼도 범례·패널·도움말·알림이 가려지지 않게) ---
  function syncChromeInsets() {
    var root = document.documentElement;
    if (!root || !root.style || typeof root.style.setProperty !== "function") { return; }
    [["header", "--hdr-h"], ["footer", "--ftr-h"]].forEach(function (pair) {
      var el = document.querySelector(pair[0]);
      if (!el || typeof el.getBoundingClientRect !== "function") { return; }
      var hgt = Math.ceil(el.getBoundingClientRect().height || 0);
      if (hgt > 0) { root.style.setProperty(pair[1], hgt + "px"); } // 0이면 CSS 기본값 유지
    });
  }
  function watchChromeInsets() {
    syncChromeInsets(); // 첫 페인트 전에 동기 측정(한 프레임 겹침 방지)
    if (typeof window.ResizeObserver === "function") {
      var ro = new window.ResizeObserver(function () { syncChromeInsets(); });
      var h = document.querySelector("header");
      var f = document.querySelector("footer");
      if (h) { ro.observe(h); }
      if (f) { ro.observe(f); }
    } else {
      window.addEventListener("resize", syncChromeInsets);
    }
  }

  // --- 라이브(읽기 전용 GET + If-None-Match 304 + 다중 브레인 전환) -----------------
  function poll(force) {
    if (!META.live || !window.fetch) { return; }
    var hdrs = (!force && lastEtag) ? { "If-None-Match": "\"" + lastEtag + "\"" } : {};
    var url = currentProfile ? ("graph.json?profile=" + encodeURIComponent(currentProfile)) : "graph.json";
    window.fetch(url, { method: "GET", cache: "no-store", credentials: "same-origin", headers: hdrs })
      .then(function (r) {
        if (r.status === 304) { return null; }
        if (!r.ok) { return Promise.reject(new Error(String(r.status))); }
        var et = r.headers.get("ETag");
        if (et) { lastEtag = et.replace(/"/g, ""); }
        return r.json();
      })
      .then(function (d) {
        if (!d) { return; }
        if (d.meta && d.meta.tpl_hash && META.tpl_hash && d.meta.tpl_hash !== META.tpl_hash) {
          window.location.reload();
          return;
        }
        var sel = state.selected >= 0 && nodes[state.selected] ? nodes[state.selected].id : null;
        load(d);
        state.selected = sel && byId[sel] ? byId[sel].idx : -1;
        showPanel(state.selected);
        syncToggleButtons();
        if (!firstFitDone) { firstFitDone = true; fitVisible(false); }
        document.getElementById("live").textContent = fmt("live_updated", { time: new Date().toLocaleTimeString() });
      }, function () { document.getElementById("live").textContent = t("live_error"); });
  }

  loadPrefs();
  resize();
  load(DATA);
  applyI18n();
  watchChromeInsets();
  // 첫 화면: 그래프 크기(50개든 500개든)와 무관하게 별자리 전체가 화면에 들어오도록 자동 맞춤
  fitVisible(false);
  firstFitDone = true;
  // 자동 검증 훅: 테스트 하네스가 window.__ARODAM_ATLAS_TEST__ 객체를 미리 둔 경우에만 읽기 전용 조회 함수를 단다
  var testHook = window.__ARODAM_ATLAS_TEST__;
  if (testHook && typeof testHook === "object") {
    testHook.nodes = function () { return nodes; };
    testHook.proj = function () { return proj; };
    testHook.visible = function (i) { return nodes[i] ? visible(nodes[i]) : false; };
    testHook.setQuery = function (q) { state.query = String(q || "").trim(); recomputeQuery(); return queryHits.slice(); };
    testHook.view = function () { return { morphT: state.morphT, viewMode: state.viewMode }; };
    testHook.metrics = function () { return { worldR2: worldR2, worldR3: worldR3, focal: focalLen(), stars: starCount }; };
  }
  if (META.live) { window.setInterval(function () { poll(false); }, 15000); }
  window.requestAnimationFrame(loop);
})();
