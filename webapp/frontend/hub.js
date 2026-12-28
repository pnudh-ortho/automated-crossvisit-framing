/* PPT Template Hub. 편집 문서(DOC) 하나가 진실이다 — 고르기도 칸 편집도 이 문서를 고친다. */
const CS = CrocsSlide, esc = CS.esc;
const $ = (q, r = document) => r.querySelector(q), $$ = (q, r = document) => [...r.querySelectorAll(q)];
const clone = o => JSON.parse(JSON.stringify(o));
const nid = () => "e" + Math.random().toString(36).slice(2, 10);
const SIZE = {"16:9": [33.867, 19.05], "4:3": [25.4, 19.05]};
const DRAFT = "crocs-hub-draft";
let LAY = {}, THEMES = {}, LOGOS = {}, LOGO_AR = {}, PAPER = [], CUT = [], LIST = [], DOC = null, VIEW = "build", SEC = "info", ACTION = 0;
let CUR = 0, SEL = new Set(), HIST = [], FUT = [], CLIP = [], SNAP = true, GRID = false, DIRTY = false;

/* ── 서버 ── */
async function api(url, opt = {}){
  if(opt.json !== undefined){ opt.body = JSON.stringify(opt.json); opt.headers = {"Content-Type": "application/json"}; delete opt.json; }
  const r = await fetch(url, opt);
  if(opt.blob && r.ok) return r.blob();
  const t = await r.text(); let d = null;
  try{ d = JSON.parse(t); }catch(e){}
  if(!r.ok) throw new Error((d && typeof d.detail === "string" && d.detail) || `오류 ${r.status}`);
  return d;
}
let toastT;
function toast(msg, bad){ const t = $("#toast"); t.textContent = msg; t.className = "on" + (bad ? " bad" : ""); clearTimeout(toastT); toastT = setTimeout(() => t.className = "", bad ? 4600 : 2200); }
async function busy(fn){
  document.body.classList.add("busy");
  try{ return await fn(); }catch(e){ toast(e.message, true); }finally{ document.body.classList.remove("busy"); }
}

/* ── 문서 ── */
const size = (d = DOC) => d.size || SIZE[d.ratio];
const pal = (d = DOC) => ({...(THEMES[d.theme] || THEMES.white), ...d.colors});
const drawOpt = (d = DOC, more) => ({size: size(d), pal: pal(d), logos: LOGOS, label: d.label, ...more});
const svg = (s, d = DOC, more) => CS.svg(s, drawOpt(d, more));
const layoutsOf = (key, ratio = DOC.ratio) => {
  const secs = LAY[ratio].sections, s = secs.find(x => x.key === key);
  return s ? s.layouts : [{id: "blank", name: "빈 장", by: "", slides: [{els: []}]}, ...secs.filter(x => x.key !== "visit").flatMap(x => x.layouts)];
};
const secOf = key => DOC.sections.find(s => s.key === key);
const ofSec = key => DOC.slides.filter(s => s.section === key);
function made(key, lay){
  const sec = secOf(key);
  return lay.slides.map(s => ({section: key, name: lay.name, by: lay.by, layout: lay.id, use: sec.use,
    els: clone(s.els).map(e => ({...e, id: nid()}))}));
}
function newDoc(ratio = "16:9", picks = {info: "i1", face: "f1", io: "o1", visit: "v1", xray: "x1"}, more = {}){
  const d = {format: 1, id: "", name: "새 템플릿", ratio, theme: "white", colors: {}, label: {date: "yyyy.mm.dd", visit: "num"},
    logo: {on: Object.keys(LOGOS).length > 0, size: "m", pos: "auto", scope: "all", mark: 0},
    sections: LAY[ratio].sections.map(({key, name, use, required}) => ({key, name, use, required: !!required})), slides: [], ...more};
  DOC = d;
  for(const s of d.sections){
    const lay = picks[s.key] && layoutsOf(s.key).find(l => l.id === picks[s.key]);
    if(lay) d.slides.push(...made(s.key, lay));
  }
  placeLogos();
  return d;
}
/* 바꾼 뒤에 부른다 — 되돌리기 기록과 임시 저장 */
let BEFORE = "";
function commit(){
  const now = JSON.stringify(DOC);
  if(now === BEFORE) return;
  HIST.push(BEFORE); if(HIST.length > 200) HIST.shift();
  FUT = []; BEFORE = now; DIRTY = true;
  try{ localStorage.setItem(DRAFT, now); }catch(e){}
  drawActs();
}
function open(doc, dirty = false){
  DOC = doc; BEFORE = JSON.stringify(doc); HIST = []; FUT = []; SEL.clear(); CUR = 0; DIRTY = dirty;
  if(!secOf(SEC)) SEC = DOC.sections[0].key;
}
function travel(from, to){
  if(!from.length) return;
  to.push(BEFORE); BEFORE = from.pop(); DOC = JSON.parse(BEFORE); DIRTY = true;
  CUR = Math.min(CUR, DOC.slides.length - 1); SEL = new Set([...SEL].filter(id => cur() && cur().els.some(e => e.id === id)));
  try{ localStorage.setItem(DRAFT, BEFORE); }catch(e){}
  render();
}
const undo = () => travel(HIST, FUT), redo = () => travel(FUT, HIST);
const cur = () => DOC.slides[CUR];

/* 항목의 장을 바꿔 끼운다. more 면 더한다 */
function pick(key, slides, more){
  const at = DOC.slides.findIndex(s => s.section === key);
  if(!more) DOC.slides = DOC.slides.filter(s => s.section !== key);
  const order = DOC.sections.map(s => s.key), my = order.indexOf(key);
  let i = more ? DOC.slides.map(s => s.section).lastIndexOf(key) + 1 : at;
  if(!more && at < 0 || more && i <= 0){ i = DOC.slides.findIndex(s => order.indexOf(s.section) > my); if(i < 0) i = DOC.slides.length; }
  DOC.slides.splice(i, 0, ...slides);
  placeLogos(); commit();
}
/* 비율을 바꾼다. Hub 의 장은 그 비율의 것으로, 손댄 장은 자리를 옮겨 맞춘다 */
function setRatio(r){
  if(DOC.ratio === r && !DOC.size) return;
  const from = size(), to = SIZE[r], old = DOC.ratio;
  const clean = s => { const l = s.layout && layoutsOf(s.section, old).find(x => x.id === s.layout);
    const key = els => JSON.stringify(els.filter(e => e.t !== "logo").map(({id, ...e}) => e));
    return l && !DOC.size ? l.slides.findIndex(x => key(x.els) === key(s.els)) : -1; };
  DOC.slides = DOC.slides.map(s => {
    const n = clean(s), l = n >= 0 && layoutsOf(s.section, r).find(x => x.id === s.layout);
    return l ? {...s, els: clone(l.slides[n].els).map(e => ({...e, id: nid()}))} : rescale(s, from, to);
  });
  DOC.ratio = r; delete DOC.size; placeLogos(); commit(); render();
}
function rescale(s, from, to){
  const kx = to[0] / from[0], ky = to[1] / from[1], k = Math.min(kx, ky);
  return {...s, els: s.els.map(e => {
    const o = {...e, x: e.x * kx, y: e.y * ky, w: e.w * kx, h: e.h * ky};
    if(e.t === "photo" || e.t === "logo"){ o.w = e.w * k; o.h = e.h * k; o.x += (e.w * kx - o.w) / 2; o.y += (e.h * ky - o.h) / 2; }
    if(e.pt) o.pt = Math.round(e.pt * k * 10) / 10;
    return o;
  })};
}

/* ── 로고 ──────────────────────────────────────────────────────────────────── */
/* 글이 실제로 차지하는 자리. 글상자는 넉넉히 잡아 두므로 상자로 재면 자리가 없어진다 */
function inkBox(e){
  if(e.t !== "text" || e.memo) return e;
  const lines = CS.fill(e.text, CS.demo(DOC.label)).split("\n"), em = (e.pt || 18) * CS.PT;
  const w = Math.min(e.w, Math.max(...lines.map(l => [...l].reduce((a, c) => a + (c.charCodeAt(0) > 255 ? 1 : .58), 0))) * em);
  return {x: e.align === "r" ? e.x + e.w - w : e.align === "c" ? e.x + (e.w - w) / 2 : e.x, y: e.y, w, h: Math.max(lines.length * em * 1.3, .1)};
}
const hits = (a, b, m = .12) => a.x < b.x + b.w + m && b.x < a.x + a.w + m && a.y < b.y + b.h + m && b.y < a.y + a.h + m;
const inside = (a, b) => a.x >= b.x && a.y >= b.y && a.x + a.w <= b.x + b.w && a.y + a.h <= b.y + b.h;
function logoSpot(s, ar){
  const [W, H] = size(), h0 = {s: .8, m: 1.15, l: 1.7}[DOC.logo.size] || 1.15, m = .45;
  const things = s.els.filter(e => e.t !== "logo").map(e => ({e, b: inkBox(e)}));
  for(const k of [1, .85, .7, .55]){
    let h = h0 * k, w = h * ar; const wmax = {s: 4.5, m: 6.5, l: 9.5}[DOC.logo.size] * k;
    if(w > wmax){ w = wmax; h = w / ar; }
    const L = m, R = W - m - w, T = m, B = H - m - h, C = (W - w) / 2;
    const spots = {br: [R, B], tr: [R, T], bl: [L, B], tl: [L, T], bc: [C, B], tc: [C, T]};
    if(DOC.logo.pos !== "auto") return {x: spots[DOC.logo.pos][0], y: spots[DOC.logo.pos][1], w, h};
    for(const p of Object.values(spots)){
      const b = {x: p[0], y: p[1], w, h};
      // 색판은 완전히 그 안에 들어갈 때만 위에 얹는다
      if(things.every(({e, b: o}) => !hits(b, o) || (e.t === "rect" && inside(b, o)))) return b;
    }
  }
  return null;
}
/* 워터마크: 한가운데 크게, 맨 뒤에. 사진이 그 위를 덮는다 */
function markEl(ar, op = DOC.logo.mark || 10){
  const [W, H] = size(), w = Math.min(H * .6 * ar, W * .6), h = w / ar;
  return {id: nid(), t: "logo", mark: true, auto: true, op, x: (W - w) / 2, y: (H - h) / 2, w, h};
}
/* 자동 위치인 로고만 다시 잡는다. 사람이 옮긴 로고는 그대로 둔다 */
function placeLogos(){
  const ar = LOGO_AR.light || LOGO_AR.dark;
  DOC.slides.forEach((s, i) => {
    const own = s.els.filter(e => e.t === "logo" && !e.auto), mine = own.filter(e => !e.mark);
    s.els = s.els.filter(e => !(e.t === "logo" && e.auto));
    if(DOC.logo.mark && ar && !s.nomark && own.length === mine.length && !(DOC.logo.scope === "first" && i)) s.els.unshift(markEl(ar));
    if(!DOC.logo.on || !ar || s.nologo || mine.length || (DOC.logo.scope === "first" && i)) return;
    const b = logoSpot(s, ar);
    if(b) s.els.push({id: nid(), t: "logo", auto: true, ...b});
  });
}
async function loadLogos(info){
  LOGOS = {}; LOGO_AR = {}; PAPER = info.paper || []; CUT = info.cut || [];
  await Promise.all((info.logos || []).map(k => new Promise(ok => {
    const url = `/api/brand/${k}.png?t=${info.logo_at[k]}`, im = new Image();
    im.onload = () => { LOGOS[k] = url; LOGO_AR[k] = im.naturalWidth / im.naturalHeight; ok(); }; im.onerror = ok; im.src = url;
  })));
}
function logoPop(btn){
  const old = $(".pop"); if(old){ old.remove(); btn.classList.remove("on"); return; }
  const p = document.createElement("div"); p.className = "pop"; btn.classList.add("on");
  const r = btn.getBoundingClientRect(); p.style.top = r.bottom + 10 + "px"; p.style.left = Math.max(10, Math.min(innerWidth - 376, r.left - 130)) + "px";
  const has = Object.keys(LOGOS).length > 0;
  const opt = (k, list) => `<div class="op">${list.map(([v, t]) => `<button data-k="${k}" data-v="${v}" class="${(DOC.logo[k] || 0) === v ? "on" : ""}">${t}</button>`).join("")}</div>`;
  p.innerHTML = `<h4>로고</h4><div class="two">${["light", "dark"].map(k => `<button data-up="${k}" class="${k === "dark" ? "d" : ""} ${LOGOS[k] ? "has" : ""}">${LOGOS[k] ? `<img src="${LOGOS[k]}" alt="">` : "+ PNG"}</button>`).join("")}
    ${[["light", "밝은 배경"], ["dark", "어두운 배경"]].map(([k, t]) => `<p>${t}${LOGOS[k] ? `${CUT.includes(k) ? `<button data-cut="${k}">배경 되돌리기</button>` : PAPER.includes(k) ? `<button data-cut="${k}">배경 지우기</button>` : ""}<button data-rm="${k}">삭제</button>` : ""}</p>`).join("")}</div>` +
    (has ? `<h4>워터마크</h4>${opt("mark", [[0, "없음"], [6, "연하게"], [10, "보통"], [18, "진하게"]])}
    <h4>로고 표시</h4>${`<div class="op"><button data-on="1" class="${DOC.logo.on ? "on" : ""}">넣기</button><button data-on="" class="${DOC.logo.on ? "" : "on"}">빼기</button></div>`}
    <h4>위치</h4>${opt("pos", [["auto", "자동"], ["tl", "좌상"], ["tr", "우상"], ["bl", "좌하"], ["br", "우하"]])}
    <h4>크기</h4>${opt("size", [["s", "작게"], ["m", "보통"], ["l", "크게"]])}
    <h4>적용</h4>${opt("scope", [["all", "전체"], ["first", "첫 장만"]])}` : "") + `<div class="end"><button class="btn p" data-x>완료</button></div>`;
  document.body.append(p);
  const again = () => { render(); $$(".pop").forEach(x => x.remove()); const b = $("#lgb"); if(b) logoPop(b); };
  p.onclick = e => {
    const b = e.target.closest("button"); if(!b) return;
    if("x" in b.dataset){ p.remove(); $("#lgb").classList.remove("on"); }
    else if(b.dataset.up){ upload("#f-png", async f => { const r = await sendLogo(b.dataset.up, f); if(r){ DOC.logo.on = true; placeLogos(); commit(); again(); } }); }
    else if(b.dataset.rm) busy(async () => { await loadLogos(await api(`/api/brand/${b.dataset.rm}`, {method: "DELETE"})); placeLogos(); commit(); again(); });
    else if(b.dataset.cut) busy(async () => { await loadLogos(await api(`/api/brand/${b.dataset.cut}/cut`, {method: "POST"})); again(); });
    else if(b.dataset.k === "mark"){ const v = DOC.logo.mark = +b.dataset.v;         // 옮겨 둔 워터마크는 자리를 지키고 진하기만 바꾼다
      for(const s of DOC.slides){ if(!v) s.els = s.els.filter(x => !x.mark); else { delete s.nomark; s.els.forEach(x => { if(x.mark) x.op = v; }); } } placeLogos(); commit(); again(); }
    else if("on" in b.dataset){ DOC.logo.on = !!b.dataset.on; if(DOC.logo.on) DOC.slides.forEach(s => delete s.nologo); else DOC.slides.forEach(s => s.els = s.els.filter(x => x.t !== "logo" || x.mark)); placeLogos(); commit(); again(); }
    else if(b.dataset.k){ DOC.logo[b.dataset.k] = b.dataset.v; DOC.logo.on = true;
      DOC.slides.forEach(s => s.els.forEach(x => { if(x.t === "logo" && !x.mark) x.auto = true; })); placeLogos(); commit(); again(); }
  };
  p.ondragover = e => e.preventDefault();
  p.ondrop = async e => { e.preventDefault(); const b = e.target.closest("[data-up]"), f = e.dataTransfer.files[0];
    if(b && f && await sendLogo(b.dataset.up, f)){ DOC.logo.on = true; placeLogos(); commit(); again(); } };
}
const sendLogo = (kind, f) => busy(async () => {
  const fd = new FormData(); fd.append("file", f);
  const r = await api(`/api/brand/${kind}`, {method: "POST", body: fd});
  await loadLogos(r); if(r.small) toast("해상도 낮음");
  return r;
});
function upload(id, fn){ const i = $(id); i.value = ""; i.onchange = () => i.files[0] && fn(i.files[0]); i.click(); }

/* ── 화면 전환 ── */
function go(v){ VIEW = v; SEL.clear(); $$(".pop").forEach(p => p.remove()); render(); }
function render(){
  const v = $("#view");
  $("#back").hidden = VIEW === "build";
  if(VIEW === "build") drawBuild(v); else if(VIEW === "edit") drawEdit(v); else drawList(v);
  drawActs();
}
function drawActs(){
  const a = $("#acts");
  a.innerHTML = VIEW === "list" ? `<button class="btn" data-a="open">파일 열기</button><button class="btn p" data-a="new">+ 새 템플릿</button>`
    : VIEW === "edit" ? `<button class="btn ic" data-a="undo" title="실행 취소 (Ctrl+Z)" ${HIST.length ? "" : "disabled"}>↶</button><button class="btn ic" data-a="redo" title="다시 실행 (Ctrl+Y)" ${FUT.length ? "" : "disabled"}>↷</button>
      <button class="btn" data-a="reset">초기화</button><button class="btn" data-a="prev">PPT 미리보기</button><button class="btn p" data-a="save">저장</button>`
    : `<button class="btn" data-a="list">내 템플릿</button><button class="btn" data-a="ppt">업로드</button>`;
}
$("#acts").onclick = e => {
  const k = (e.target.closest("[data-a]") || {dataset: {}}).dataset.a;
  ({undo, redo, save, prev: previewPpt, reset: resetSlide, list: () => go("list"), ppt: () => upload("#f-ppt", f => importPpt(f, null)),
    new: startNew, open: () => upload("#f-doc", openFile)}[k] || (() => {}))();
};
$("#back").onclick = () => go("build");

/* ── 고르기 ── */
function drawBuild(v){
  const keep = $(".cards", v), top = keep && keep.dataset.sec === SEC ? keep.scrollTop : 0;
  const sec = secOf(SEC), [W, H] = size(), P = pal(), on = new Set(ofSec(SEC).map(s => s.layout));
  const done = k => { const l = ofSec(k); return l.length ? [...new Set(l.map(s => s.name))].join(", ") : ""; };
  const lays = layoutsOf(SEC);
  v.innerHTML = `<div class="build ${DOC.ratio === "4:3" ? "r43" : ""}" style="--ar:${W}/${H}"><div class="bmain">
    <div class="nav"><h1>PPT Template Hub</h1>${DOC.sections.map((s, i) => { const d = done(s.key);
      return `<button class="st ${s.key === SEC ? "on" : ""} ${d ? "ok" : ""}" data-sec="${esc(s.key)}" draggable="true"><i>${d && s.key !== SEC ? "✓" : i + 1}</i><b>${esc(s.name)}</b><em class="${!d && s.required ? "q" : ""}">${esc(d || (s.required ? "필수" : ""))}</em></button>`; }).join("")}
      <button class="add" data-add>+ 항목 추가</button></div>
    <div class="pickc"><div class="top"><h2>${esc(sec.name)}<span>${lays.length}</span></h2><span class="sp"></span>
      ${sec.required || LAY[DOC.ratio].sections.some(s => s.key === SEC) ? "" : `<button class="rd" data-rmsec>항목 삭제</button>`}
      <button class="btn lgb" id="lgb">${LOGOS.light || LOGOS.dark ? `<img src="${LOGOS.light || LOGOS.dark}" alt="로고">` : "+ 로고"}</button>
      <div class="sw">${Object.entries(THEMES).map(([k, t]) => `<button data-th="${k}" title="${t.name}" style="background:#${t.bg}" class="${DOC.theme === k && !DOC.colors.bg ? "on" : ""}"></button>`).join("")}
        <label title="다른 색" class="${DOC.colors.bg ? "on" : ""}" style="${DOC.colors.bg ? `background:#${P.bg};color:transparent` : ""}">+<input type="color" value="#${P.bg}" data-bg></label></div>
      <div class="seg">${["16:9", "4:3"].map(r => `<button data-r="${r}" class="${DOC.ratio === r && !DOC.size ? "on" : ""}">${r}</button>`).join("")}</div></div>
    <div class="cards" data-sec="${esc(SEC)}">${lays.map(l => `<div class="card ${on.has(l.id) ? "on" : ""}"><button class="th" data-z="${l.id}" aria-label="${esc(l.name)} 크게 보기" style="width:100%">${svg(withLogo(l.slides[0]))}</button><button class="ck" data-l="${l.id}" aria-pressed="${on.has(l.id)}" aria-label="${esc(l.name)} 선택" title="선택">✓</button>
      ${on.size && !on.has(l.id) ? `<button class="more" data-more="${l.id}">+ 추가</button>` : ""}<div class="nm">${esc(l.name)}${l.slides.length > 1 ? ` · ${l.slides.length}장` : ""}<span>${esc(l.by || "")}</span></div></div>`).join("")}
      ${ofSec(SEC).filter(s => !lays.some(l => l.id === s.layout)).map(s => `<div class="card on"><button class="th" data-mine="${DOC.slides.indexOf(s)}" aria-label="크게 보기" style="width:100%">${svg(s)}</button><button class="ck" data-own="${DOC.slides.indexOf(s)}" aria-pressed="true" aria-label="빼기" title="빼기">✓</button><div class="nm">${esc(s.name || "내 PPT")}<span>${esc(s.by || "")}</span></div></div>`).join("")}
      <button class="card" data-up><span class="th own">+ PPT 업로드</span></button></div></div></div>
    <div class="foot"><div class="t"><input class="name" id="name" value="${esc(DOC.name)}" maxlength="60" aria-label="템플릿 이름"><span>${DOC.slides.length}장</span></div>
      <div class="strip">${DOC.sections.map(s => { const l = ofSec(s.key); return `<button data-sec="${esc(s.key)}" ${l.length ? `data-mine="${DOC.slides.indexOf(l[0])}"` : ""} class="${s.key === SEC ? "now" : ""}">${l.length ? `<span class="th">${svg(l[0])}${l.length > 1 ? `<u>${l.length}장</u>` : ""}</span>` : `<span class="th e">미선택</span>`}${esc(s.name)}</button>`; }).join("")}</div>
      <button class="btn" data-edit ${DOC.slides.length ? "" : "disabled"}>칸 편집</button><button class="btn p" data-save ${DOC.slides.some(s => s.use === "visit") ? "" : "disabled"}>저장</button></div></div>`;
  $(".cards", v).scrollTop = top;
  const toggle = (id, more) => {
    if(!more && on.has(id)){
      if(sec.required && ofSec(SEC).every(s => s.layout === id)) return toast(`${sec.name} 필요`, true);
      DOC.slides = DOC.slides.filter(s => !(s.section === SEC && s.layout === id)); placeLogos(); commit();
    }else pick(SEC, made(SEC, lays.find(l => l.id === id)), more);
    render();
  };
  v.onclick = e => {
    const b = e.target.closest("button"); if(!b) return; const d = b.dataset;
    if(d.sec){ SEC = d.sec; render(); if(d.mine) zoomMine(+d.mine); }
    else if(d.z) zoomLayouts(lays, d.z, on, toggle);
    else if(d.mine) zoomMine(+d.mine);
    else if(d.l) toggle(d.l);
    else if(d.more){ pick(SEC, made(SEC, lays.find(l => l.id === d.more)), true); render(); }
    else if(d.own) removeSlide(+d.own);
    else if("up" in d) upload("#f-ppt", f => importPpt(f, SEC));
    else if(d.th){ DOC.theme = d.th; DOC.colors = {}; commit(); render(); }
    else if(d.r) setRatio(d.r);
    else if("add" in d) addSection();
    else if("rmsec" in d){ DOC.slides = DOC.slides.filter(s => s.section !== SEC); DOC.sections = DOC.sections.filter(s => s.key !== SEC); SEC = DOC.sections[0].key; commit(); render(); }
    else if("edit" in d){ CUR = Math.max(0, DOC.slides.findIndex(s => s.section === SEC)); go("edit"); }
    else if("save" in d) save();
    else if(b.id === "lgb") logoPop(b);
  };
  $("#name").onchange = e => { DOC.name = e.target.value.trim() || "새 템플릿"; commit(); };
  $("[data-bg]").onchange = e => { customBg(e.target.value.slice(1).toUpperCase()); commit(); render(); };
  dragList($(".nav", v), ".st", (from, to) => { const [s] = DOC.sections.splice(from, 1); DOC.sections.splice(to, 0, s);
    const o = DOC.sections.map(x => x.key); DOC.slides = DOC.slides.map((s, i) => [s, i]).sort((a, b) => o.indexOf(a[0].section) - o.indexOf(b[0].section) || a[1] - b[1]).map(x => x[0]); placeLogos(); commit(); render(); });
}
function removeSlide(i){
  const s = DOC.slides[i], sec = secOf(s.section);
  if(sec && sec.required && ofSec(s.section).length < 2) return toast(`${sec.name} 필요`, true);
  DOC.slides.splice(i, 1); placeLogos(); commit(); render();
}

/* ── 크게 보기 ─────────────────────────────────────────────────────────────────
   pages: [{s, d, name, sub, key}] 를 ← → 로 넘긴다. acts(page) 는 그 장에서 할 일 —
   첫 단추가 Enter 다. 할 일을 하면 창을 닫는다. */
function zoom(pages, at, acts, onClose){
  const d = $("#zoom"); let i = Math.max(0, at), list = [];
  const draw = () => {
    const p = pages[i], [W, H] = p.size || size(p.d); list = acts ? acts(p) : [];
    d.innerHTML = `<div class="zm" style="--ar:${W}/${H};--r:${W / H}"><div class="zh"><b>${esc(p.name)}</b><span>${esc(p.sub || "")}</span><i></i><span>${i + 1} / ${pages.length}</span><button class="btn ic" data-x aria-label="닫기">×</button></div>
      <div class="zs">${p.svg || svg(p.s, p.d)}</div>
      <div class="zf"><button class="btn ic" data-go="-1" aria-label="이전" ${pages.length < 2 ? "hidden" : ""}>←</button><button class="btn ic" data-go="1" aria-label="다음" ${pages.length < 2 ? "hidden" : ""}>→</button><i></i>
      ${list.map((a, k) => `<button class="btn ${k ? "" : "p"}" data-act="${k}" ${a.off ? "disabled" : ""}>${esc(a.t)}</button>`).reverse().join("")}</div></div>`;
  };
  const step = n => { i = (i + n + pages.length) % pages.length; draw(); };
  const act = k => { const a = list[k]; if(!a || a.off) return; d.close(); a.fn(); };
  draw(); if(!d.open) d.showModal(); d.focus();
  d.onclick = e => {
    if(e.target === d) return d.close();
    const b = e.target.closest("button"); if(!b) return;
    if("x" in b.dataset) d.close(); else if(b.dataset.go){ step(+b.dataset.go); d.focus(); } else act(+b.dataset.act);
  };
  d.onkeydown = e => {
    if(e.key === "ArrowRight" || e.key === "ArrowLeft"){ e.preventDefault(); step(e.key === "ArrowRight" ? 1 : -1); d.focus(); }
    else if(e.key === "Enter" && !e.target.closest("button")){ e.preventDefault(); act(0); }
  };
  d.onclose = () => { const p = pages[i]; d.innerHTML = ""; if(onClose) onClose(p); };
}
const pageName = (name, n, all) => all > 1 ? `${name} · ${n + 1}번째 장` : name;
/* 고르기 화면의 카드. 닫으면 마지막에 본 카드가 보이게 옮겨 둔다 */
function zoomLayouts(lays, id, on, toggle){
  const pages = lays.flatMap(l => l.slides.map((s, n) => ({s: withLogo(s), d: DOC, name: pageName(l.name, n, l.slides.length), sub: l.by, key: l.id})));
  zoom(pages, pages.findIndex(p => p.key === id), p => on.has(p.key) ? [{t: "선택 해제", fn: () => toggle(p.key)}]
    : [{t: "선택하기", fn: () => toggle(p.key)}, ...(on.size ? [{t: "+ 추가", fn: () => toggle(p.key, true)}] : [])],
    p => { const c = $(`.cards [data-z="${p.key}"]`); if(c) c.closest(".card").scrollIntoView({block: "nearest"}); });
}
const docPages = d => d.slides.map((s, n) => ({s, d, key: n, name: (d.sections.find(x => x.key === s.section) || {}).name || d.name, sub: s.name}));
/* 지금 만들고 있는 템플릿을 처음부터 끝까지 */
const zoomMine = at => zoom(docPages(DOC), at, p => [{t: "편집", fn: () => { CUR = p.key; go("edit"); }}]);

/* 카드에도 로고가 놓일 자리를 보여 준다 */
function withLogo(s){
  const ar = LOGO_AR.light || LOGO_AR.dark; if(!ar || DOC.logo.scope === "first") return s;
  const b = DOC.logo.on && logoSpot(s, ar), m = DOC.logo.mark;
  return {...s, els: [...(m ? [markEl(ar)] : []), ...s.els, ...(b ? [{t: "logo", ...b}] : [])]};
}
function customBg(bg){
  const v = i => parseInt(bg.slice(i, i + 2), 16), dark = CS.lum(bg) < 128;
  const mix = k => [0, 2, 4].map(i => Math.round(v(i) + ((dark ? 255 : 0) - v(i)) * k).toString(16).padStart(2, "0")).join("").toUpperCase();
  DOC.theme = dark ? "black" : "white";
  DOC.colors = {bg, ink: dark ? "FFFFFF" : "1B1F24", line: mix(dark ? .32 : .22), panel: mix(dark ? .13 : .07), accent: dark ? "9CC2F0" : "2C5FA3"};
}
function dragList(box, q, move){
  let from = -1; const items = () => $$(q, box);
  box.ondragstart = e => { const t = e.target.closest(q); from = items().indexOf(t); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", ""); };
  box.ondragover = e => { const t = e.target.closest(q); if(from < 0 || !t) return; e.preventDefault(); items().forEach(x => x.classList.toggle("drop", x === t)); };
  box.ondragend = () => { from = -1; items().forEach(x => x.classList.remove("drop")); };
  box.ondrop = e => { const t = e.target.closest(q), to = items().indexOf(t), f = from; from = -1; if(f < 0 || to < 0 || f === to) return; e.preventDefault(); move(f, to); };
}
async function addSection(){
  const r = await ask("항목 추가", `<input class="in" name="n" maxlength="20" placeholder="이름" style="width:320px" required><h4 style="margin:14px 0 7px;font-size:13px">넣는 때</h4><select class="in" name="u"><option value="first">초진</option><option value="visit">내원마다</option><option value="optional">사진이 있을 때</option></select>`, "추가");
  if(!r || !r.n.trim()) return;
  const key = "c" + nid().slice(1); DOC.sections.push({key, name: r.n.trim(), use: r.u, required: false}); SEC = key; commit(); render();
}

/* ── 창 ── */
function ask(title, body, ok = "확인", more = ""){
  const d = $("#dlg");
  d.innerHTML = `<form class="dl" method="dialog"><h3>${esc(title)}</h3><div class="b">${body}</div><div class="e">${more}<button class="btn" value="">취소</button><button class="btn p" value="ok">${esc(ok)}</button></div></form>`;
  d.showModal(); const f = $("input:not([type=checkbox]),select", d); if(f) f.focus();
  // Enter 는 '취소'가 아니라 확인이다 — 폼의 첫 단추가 취소라 직접 돌린다
  d.onkeydown = e => { if(e.key === "Enter" && e.target.matches("input")){ e.preventDefault(); $(".btn.p", d).click(); } };
  return new Promise(res => d.onclose = () => res(d.returnValue === "ok" ? Object.fromEntries(new FormData($("form", d))) : null));
}

/* ── PPT 업로드 ── */
async function importPpt(file, key){
  const r = await busy(async () => { const fd = new FormData(); fd.append("file", file); return api("/api/templates/import", {method: "POST", body: fd}); });
  if(!r) return;
  if(!r.slides.length) return toast("장이 없습니다", true);
  const src = {ratio: r.ratio, size: r.size, theme: "white", colors: {}, label: {...DOC.label, ...r.label}};
  const look = s => ({...s, els: s.els});
  const palOf = s => { const d = CS.lum(s.bg) < 128; return {...THEMES[d ? "black" : "white"], bg: s.bg}; };
  // 처음 고른 것: 한 항목이면 그 항목으로 보이는 마지막 장, 통째로면 항목마다 앞의 장(내원 기록은 마지막 차수)
  const visits = r.slides.filter(s => s.section === "visit"), last = visits[visits.length - 1];
  const picked = new Set(key ? [(r.slides.filter(s => s.section === key).pop() || r.slides.filter(s => s.photos).pop() || r.slides[0]).no]
    : r.slides.filter(s => s.section !== "visit" || s === last).filter(s => s.els.length).map(s => s.no));
  const kept = {}; for(const s of r.slides) for(const t of s.texts) kept[t.id] = t.keep;
  const d = $("#dlg"), secs = key ? null : DOC.sections;
  const pic = s => CS.svg(look(s), {size: r.size || SIZE[r.ratio], pal: palOf(s), label: src.label, logos: {}});
  const flip = n => { picked.has(n) ? picked.delete(n) : picked.add(n); draw(); };
  const draw = () => {
    const [W, H] = r.size || SIZE[r.ratio], top = ($(".igrid", d) || {}).scrollTop || 0;
    const texts = r.slides.filter(s => picked.has(s.no)).flatMap(s => s.texts);
    d.innerHTML = `<div class="dl"><h3>${esc(file.name)}</h3><div class="b imp"><div class="igrid" style="--ar:${W}/${H}">${r.slides.map(s => `<div class="card ${picked.has(s.no) ? "on" : ""}"><button class="th" data-z="${s.no}" aria-label="${s.no}번 장 크게 보기" style="width:100%">${pic(s)}</button><button class="ck" data-no="${s.no}" aria-pressed="${picked.has(s.no)}" aria-label="${s.no}번 장 넣기" title="넣기">✓</button>
      <div class="nm">${s.no}<span>${secs ? `<select data-s="${s.no}">${secs.map(x => `<option value="${esc(x.key)}" ${x.key === s.section ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select>` : ""}</span></div></div>`).join("")}</div>
      <div class="keep"><h4 style="margin:0 0 6px">남길 글</h4>${texts.length ? texts.map(t => `<label><input type="checkbox" data-t="${esc(t.id)}" ${kept[t.id] ? "checked" : ""}><span>${esc(t.text)}</span></label>`).join("") : `<p style="color:var(--ink3)">없음</p>`}</div></div>
      <div class="e"><span class="l">사진은 저장하지 않음${Object.entries(r.skipped).map(([k, n]) => ` · ${esc(k)} ${n}`).join("")}</span><button class="btn" data-x>취소</button><button class="btn p" data-ok ${picked.size ? "" : "disabled"}>${picked.size}장 넣기</button></div></div>`;
    $(".igrid", d).scrollTop = top;
  };
  draw(); d.showModal(); d.onclose = null; d.onkeydown = null;
  d.onclick = e => {
    if(e.target.closest("[data-x]")) return d.close();
    if(e.target.closest("[data-ok]")){ d.close(); return adopt(r, src, key, picked, kept); }
    const c = e.target.closest("[data-no]"), z = e.target.closest("[data-z]");
    if(c) flip(+c.dataset.no);
    else if(z) zoom(r.slides.map(s => ({svg: pic(s), size: r.size || SIZE[r.ratio], key: s.no, name: `${s.no}번 장`})), r.slides.findIndex(s => s.no === +z.dataset.z),
      p => [{t: picked.has(p.key) ? "빼기" : "넣기", fn: () => flip(p.key)}]);
  };
  d.onchange = e => {
    if(e.target.dataset.t) kept[e.target.dataset.t] = e.target.checked;
    if(e.target.dataset.s) r.slides.find(s => s.no === +e.target.dataset.s).section = e.target.value;
  };
}
function adopt(r, src, key, picked, kept){
  const from = r.size || SIZE[r.ratio], list = r.slides.filter(s => picked.has(s.no));
  if(!key){                                  // 통째로 올리면 그 PPT 의 크기 · 배경을 따른다
    const v = list.find(s => s.section === "visit") || list[0];
    newDoc(r.ratio, {}, {name: "내 템플릿"}); if(r.size) DOC.size = r.size;
    const t = Object.entries(THEMES).find(([, t]) => t.bg === v.bg); if(t) DOC.theme = t[0]; else customBg(v.bg);
  }
  if(list.some(s => (key || s.section) === "visit")) DOC.label = {...DOC.label, ...r.label};
  const to = size(), gray = h => { const v = [0, 2, 4].map(i => parseInt(h.slice(i, i + 2), 16)); return Math.max(...v) - Math.min(...v) < 24; };
  const same = Math.abs(from[0] - to[0]) < .01 && Math.abs(from[1] - to[1]) < .01, by = {};
  for(const s of list){
    const k = key || s.section, sec = secOf(k);
    const els = s.els.map(e => {
      const o = {...e, id: nid()};
      // 배경을 바꿔도 읽히게, 무채색 글은 이름 색으로 — 색이 있는 글은 그대로 둔다
      if(e.color && e.color.length === 6 && gray(e.color)) o.color = "ink";
      if(e.t === "text" && !kept[e.id]) Object.assign(o, {text: "", memo: true});
      if(e.t === "table" && !kept[e.id]) o.rows = e.rows.map(x => x.map(() => ""));
      return o;
    }).filter(e => e.t !== "photo" || e.w > .3 && e.h > .3);
    const one = {section: k, name: "내 PPT", by: "", layout: "", use: sec.use, els};
    (by[k] = by[k] || []).push(same ? one : rescale(one, from, to));
  }
  for(const [k, slides] of Object.entries(by)) pick(k, slides);
  SEC = key || (by.visit ? "visit" : Object.keys(by)[0]);
  CUR = Math.max(0, DOC.slides.findIndex(s => s.section === SEC));
  go("edit");
}

/* ── 저장 ── */
async function save(){
  const vis = DOC.slides.find(s => s.use === "visit");
  if(!vis){ toast("내원 기록 필요", true); return; }
  if(!DOC.id && DOC.name === "새 템플릿"){
    const r = await ask("저장", `<input class="in" name="n" maxlength="60" value="내 템플릿" style="width:340px" required>`, "저장"); if(!r) return;
    DOC.name = r.n.trim() || "내 템플릿"; commit();
  }
  await busy(async () => {
    const r = await api("/api/templates", {method: "POST", json: {doc: DOC}});
    DOC.id = r.id; BEFORE = JSON.stringify(DOC); DIRTY = false; LIST = r.templates; localStorage.removeItem(DRAFT);
    toast("저장됨"); go("list");
  });
}
const previewPpt = () => busy(async () => {
  const b = await api("/api/templates/preview", {method: "POST", json: DOC, blob: true}), a = document.createElement("a");
  a.href = URL.createObjectURL(b); a.download = `${DOC.name}_미리보기.pptx`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
});
function resetSlide(){
  const s = cur(), l = s.layout && layoutsOf(s.section).find(x => x.id === s.layout);
  if(!l) return toast("처음 모양 없음");
  const n = ofSec(s.section).filter(x => x.layout === s.layout).indexOf(s);
  s.els = clone((l.slides[n] || l.slides[0]).els).map(e => ({...e, id: nid()})); delete s.nologo; delete s.nomark; delete s.bg; SEL.clear(); placeLogos(); commit(); render();
}

/* ── 내 템플릿 ── */
const PRESETS = [
  ["심플", "16:9", {info: "i1", face: "f1", io: "o1", visit: "v1", xray: "x1"}, {}],
  ["네이비 사이드", "16:9", {info: "i4", face: "f3", io: "o4", visit: "v11", xray: "x2"}, {theme: "navy"}],
  ["십자 클래식", "4:3", {info: "i1", face: "f2", io: "o1", visit: "v3"}, {theme: "black", label: {date: "yy.mm.dd", visit: "letter"}}],
  ["초진 비교", "16:9", {info: "i3", face: "f5", io: "o7", visit: "v8", xray: "x6"}, {}],
  ["정면 확대", "16:9", {info: "i5", face: "f10", io: "o5", visit: "v4", xray: "x3"}, {theme: "ivory"}],
  ["진료 기록", "16:9", {info: "i6", face: "f1", io: "o11", visit: "v14", xray: "x5"}, {theme: "gray"}],
];
const TDOC = {};
function drawList(v){
  const card = (thumb, name, right, tools) => `<div class="lc"><div class="card">${thumb}<div class="nm">${esc(name)}${right}</div></div><div class="tools">${tools}</div></div>`;
  const keepDoc = DOC;
  const pres = PRESETS.map(([n, r, p, m]) => { const d = clone(newDoc(r, p, clone(m))); return {...d, name: n}; });
  DOC = keepDoc;
  let BI = "";
  const vis = d => d.slides.find(s => s.use === "visit") || d.slides[0];
  const box = (d, attr) => `<button class="th" ${attr} style="--ar:4/3;width:100%">${svg(vis(d), d)}</button>`;
  v.innerHTML = `<div class="list"><div class="in2"><h1>내 템플릿</h1><div class="lcards">${LIST.map(t => {
    const d = t.builtin ? null : TDOC[t.id + "@" + t.rev];
    const th = t.builtin ? `<button class="th" data-bi aria-label="크게 보기" style="--ar:4/3;width:100%">${BI = svg(clone(layoutsOf("visit", "4:3").find(l => l.id === "v3").slides[0]), {ratio: "4:3", theme: "black", colors: {}, label: {date: "yy.mm.dd", visit: "letter"}}).replace("#L", "(재진 L)")}</button>`
      : d ? box(d, `data-zt="${t.id}" aria-label="크게 보기"`) : `<button class="th" style="--ar:4/3;width:100%"></button>`;
    return card(th, t.name, `${t.default ? `<b class="badge">기본</b>` : ""}<span>${t.ratio} · ${t.pages}장</span>`,
      (t.default ? "" : `<button class="lk" data-df="${t.id}">기본으로</button>`) + (t.builtin ? "" : `<button class="lk" data-ed="${t.id}">편집</button><button class="lk" data-cp="${t.id}">복제</button><button class="lk" data-ex="${t.id}">내보내기</button>${ONLINE_ON ? `<button class="lk" data-sh="${t.id}">공유</button>` : ""}<button class="rd" data-rm="${t.id}">삭제</button>`));
  }).join("")}</div><div id="online"></div><h2>기본 템플릿</h2><div class="lcards">${pres.map((d, i) => card(box(d, `data-zp="${i}" aria-label="크게 보기"`), d.name, `<span>${d.ratio} · ${d.slides.length}장</span>`, `<button class="lk" data-pr="${i}">선택</button>`)).join("")}</div></div></div>`;
  const need = LIST.filter(t => !t.builtin && !TDOC[t.id + "@" + t.rev]);
  if(need.length) Promise.all(need.map(async t => { TDOC[t.id + "@" + t.rev] = norm((await api(`/api/templates/${t.id}`)).doc); })).then(() => VIEW === "list" && drawList(v)).catch(e => toast(e.message, true));
  const doc = id => { const t = LIST.find(x => x.id === id); return clone(TDOC[id + "@" + t.rev]); };
  v.onclick = async e => {
    const b = e.target.closest("button"); if(!b) return; const d = b.dataset;
    const start = async i => { if(await leave()){ open(pres[i], true); go("build"); } };
    const edit = async (id, at) => { if(DOC.id !== id && !await leave()) return; if(DOC.id !== id || !DIRTY) open(norm(doc(id))); if(at === undefined) return go("build"); CUR = Math.min(at, DOC.slides.length - 1); go("edit"); };
    const front = x => Math.max(0, x.slides.indexOf(vis(x)));
    if(d.pr) start(+d.pr);
    else if(d.zp){ const x = pres[+d.zp]; zoom(docPages(x), front(x), () => [{t: "선택하기", fn: () => start(+d.zp)}]); }
    else if(d.zt){ const x = norm(doc(d.zt)); zoom(docPages(x), front(x), p => [{t: "편집", fn: () => edit(d.zt, p.key)}]); }
    else if("bi" in d) zoom([{svg: BI, size: SIZE["4:3"], name: LIST.find(t => t.builtin).name}], 0);
    else if(d.ed) edit(d.ed);
    else if(d.cp){ if(await leave()){ const c = norm(doc(d.cp)); c.id = ""; c.name = (c.name + " 복사본").slice(0, 60); open(c, true); go("build"); } }
    else if(d.ex) exportDoc(doc(d.ex));
    else if(d.sh) shareDoc(d.sh, doc(d.sh));
    else if(d.on) busy(async () => { const x = norm((await api(`/api/hub/online/${encodeURIComponent(d.on)}`)).doc);
      zoom(docPages(x), front(x), () => [{t: "가져오기", fn: async () => { if(await leave()) adoptDoc(x); }}]); });
    else if(d.df) busy(async () => { LIST = (await api(`/api/templates/${d.df}/default`, {method: "POST"})).templates; render(); });
    else if(d.rm){ const t = LIST.find(x => x.id === d.rm); if(await ask(`'${t.name}' 삭제`, `<p style="margin:0">이 템플릿으로 만든 환자 PPT는 그대로 이어 쓸 수 있습니다.</p>`, "삭제"))
      busy(async () => { LIST = (await api(`/api/templates/${d.rm}`, {method: "DELETE"})).templates; if(DOC.id === d.rm) DOC.id = ""; render(); }); }
  };
  if(ONLINE_ON) drawOnline($("#online"));
}
/* 온라인 목록. 연결이 안 돼도 나머지 화면은 그대로 쓴다 */
let ONLINE_ON = false, ONLINE = null;
function drawOnline(host){
  const show = () => { if(!host.isConnected) return; host.innerHTML = !ONLINE.length ? "" : `<h2>PPT Template Hub<span>${ONLINE.length}</span></h2><div class="lcards">${ONLINE.map(o => { const d = norm(o.doc);
    return `<div class="lc"><div class="card"><button class="th" data-on="${esc(o.id)}" style="--ar:4/3;width:100%">${svg(d.slides[0], d)}</button><div class="nm">${esc(d.name)}<span>${esc(o.by || "")}</span></div></div><div class="tools" style="color:var(--ink3)">${d.ratio} · ${o.pages}장</div></div>`; }).join("")}</div>`; };
  if(ONLINE) return show();
  host.innerHTML = `<h2>PPT Template Hub</h2><p style="color:var(--ink3)">불러오는 중</p>`;
  api("/api/hub/online").then(r => { ONLINE = r.items; show(); }).catch(e => { if(host.isConnected) host.innerHTML = `<h2>PPT Template Hub</h2><p style="color:var(--ink3)">${esc(e.message)}</p>`; });
}
/* 공유 전에 나가는 글을 모두 보여 준다. 사진 · 로고는 문서에 없다 */
async function shareDoc(id, d){
  const texts = [...new Set(d.slides.flatMap(s => s.els.flatMap(e => [e.text || "", ...(e.rows || []).flat()])).map(t => t.trim()).filter(Boolean))];
  const r = await ask("공유", `<div style="width:min(520px,80vw)"><input class="in" name="by" maxlength="40" placeholder="병원 이름 (선택)"><h4 style="margin:16px 0 4px;font-size:13px;color:var(--ink3)">환자 정보 확인</h4><div class="keep" style="max-height:44vh;overflow:auto">${texts.map(t => `<label>${esc(t)}</label>`).join("") || "글 없음"}</div>
    <label style="display:flex;gap:8px;margin-top:14px"><input type="checkbox" name="ok" value="1" required> 환자 정보 없음</label></div>`, "보내기");
  if(!r) return; if(!r.ok) return toast("환자 정보 확인 필요", true);
  await busy(async () => { await api("/api/hub/share", {method: "POST", json: {id, by: r.by || ""}}); toast("보냄 · 확인 후 공개"); });
}
/* 저장된 문서는 기본값을 뺀 것이라 빠진 것을 채운다 */
function norm(d){
  const ratio = d.ratio || "16:9";
  return {format: 1, id: "", theme: "white", colors: {}, slides: [], ...d, ratio, label: {date: "yyyy.mm.dd", visit: "num", ...d.label},
    logo: {on: false, size: "m", pos: "auto", scope: "all", mark: 0, ...d.logo},
    sections: (d.sections && d.sections.length ? d.sections : LAY[ratio].sections).map(({key, name, use = "first", required}) => ({key, name, use, required: !!required})),
    slides: (d.slides || []).map(s => ({section: "", name: "", by: "", layout: "", use: "first", ...s, els: (s.els || []).map(e => ({...e, id: e.id || nid()}))}))};
}
async function leave(){ return !DIRTY || !!(await ask("저장하지 않은 변경", `<p style="margin:0">'${esc(DOC.name)}' 의 변경이 사라집니다.</p>`, "계속")); }
async function startNew(){ if(await leave()){ open(newDoc(), false); SEC = "info"; go("build"); } }
/* 로고는 병원의 것이라 파일에 담지 않는다. 자리만 남아 받는 쪽 로고가 들어간다 */
function exportDoc(d){
  d = clone(d); d.id = "";
  const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify({crocs: "template", doc: d}, null, 1)], {type: "application/json"}));
  a.download = `${d.name}.crocs.json`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
}
async function openFile(f){
  try{ const j = JSON.parse(await f.text()); if(j.crocs !== "template" || !j.doc) throw 0; if(!await leave()) return; adoptDoc(j.doc); }
  catch(e){ toast("템플릿 파일이 아닙니다", true); }
}
function adoptDoc(d){ d = norm(d); d.id = ""; d.logo.on = d.logo.on && Object.keys(LOGOS).length > 0; open(d, true); placeLogos(); commit(); go("build"); }

/* ── 시작 ── */
addEventListener("beforeunload", e => { if(DIRTY) e.preventDefault(); });
(async () => {
  const [a, b, t] = await Promise.all([api("/api/hub/layouts?ratio=16:9"), api("/api/hub/layouts?ratio=4:3"), api("/api/templates")]);
  LAY = {"16:9": a, "4:3": b}; THEMES = a.themes; LIST = t.templates; ONLINE_ON = !!t.online;
  await loadLogos(t);
  const q = new URLSearchParams(location.search);
  let draft = null; try{ draft = JSON.parse(localStorage.getItem(DRAFT)); }catch(e){}
  if(q.get("edit")) open(norm((await api(`/api/templates/${q.get("edit")}`)).doc));
  else if(draft && draft.slides) open(norm(draft), true);
  else open(newDoc());
  go(q.get("view") === "list" ? "list" : "build");
})().catch(e => toast(e.message, true));
