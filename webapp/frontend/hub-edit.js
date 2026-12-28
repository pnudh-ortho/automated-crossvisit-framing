/* 칸 편집. 무엇이든 끌어 옮기고 크기를 바꾼다. 좌표는 언제나 cm 이고 화면 배율은 그릴 때만 쓴다. */
const MIN = .3, SNAP_PX = 7;
const ONE = {photo: "사진 칸", text: "글", rect: "도형", line: "선", table: "표", logo: "로고"};
const IO_TAGS = ["io.front", "io.right", "io.left", "io.upper", "io.lower"];
const XRAY = ["파노라마", "세팔로", "치근단 1", "치근단 2", "Axial", "Coronal", "Sagittal", "모형", "사진"];
const TOKENS = [["date", "날짜"], ["visit", "차수"], ["name", "이름"], ["ortho_id", "환자번호"], ["hospital_id", "병원번호"], ["age", "나이"], ["sex", "성별"], ["cc", "주소"], ["first_date", "초진일"], ["months_tx", "치료 개월"]];
const DATES = ["yyyy.mm.dd", "yy.mm.dd", "yyyy-mm-dd", "yy-mm-dd", "yyyy/mm/dd", "mm/dd/yyyy", "dd/mm/yyyy", "yyyy년 m월 d일"];
const FONTS = ["Malgun Gothic", "Pretendard", "NanumGothic", "Noto Sans KR", "Gulim", "Dotum", "Batang", "Arial", "Calibri", "Times New Roman"];
const round = v => Math.round(v * 1000) / 1000;
const sel = () => cur().els.filter(e => SEL.has(e.id));
let SCALE = 1, DRAG = null, GUIDES = [];

function drawEdit(v){
  if(!cur()){ CUR = 0; if(!cur()) return go("build"); }
  const [W, H] = size(), top = ($(".ls", v) || {}).scrollTop || 0, ptop = ($(".insp", v) || {}).scrollTop || 0;
  v.innerHTML = `<div class="edit" style="--ar:${W}/${H}"><div class="ls">${DOC.slides.map((s, i) => `<button class="sl ${i === CUR ? "on" : ""}" data-i="${i}" draggable="true"><span class="th">${svg(s)}</span>${esc((secOf(s.section) || {}).name || s.name)}</button>`).join("")}<button class="add" data-addslide>+ 장 추가</button></div>
    <div class="cw"><div class="tb">${[["photo", "+ 사진"], ["text", "+ 글"], ["logo", "+ 로고"], ["rect", "+ 도형"], ["line", "+ 선"], ["table", "+ 표"]].map(([k, t]) => `<button data-new="${k}">${t}</button>`).join("")}<i></i><button data-t="snap" class="${SNAP ? "on" : ""}">맞춤선</button><button data-t="grid" class="${GRID ? "on" : ""}">격자</button></div>
      <div class="stage" tabindex="0"><div class="cv"></div></div><div class="bot"><span>Shift 비율 고정 · 여러 개</span><span>Alt 맞춤선 끄기</span><span>방향키 0.1 cm</span><span class="sp"></span><span id="pos"></span></div></div>
    <div class="insp"></div></div>`;
  $(".ls", v).scrollTop = top;
  const on = $(".ls .on", v); if(on) on.scrollIntoView({block: "nearest"});
  fit(); paint(); panel(); $(".insp", v).scrollTop = ptop;
  v.onclick = e => {
    const b = e.target.closest("button"); if(!b || b.closest(".insp")) return; const d = b.dataset;
    if(d.i){ CUR = +d.i; SEL.clear(); render(); }
    else if(d.new) addEl(d.new);
    else if(d.t === "snap"){ SNAP = !SNAP; b.classList.toggle("on", SNAP); }
    else if(d.t === "grid"){ GRID = !GRID; b.classList.toggle("on", GRID); paint(); }
    else if("addslide" in d) addSlide();
  };
  dragList($(".ls", v), ".sl", (f, t) => { const c = cur(), [s] = DOC.slides.splice(f, 1); DOC.slides.splice(t, 0, s); CUR = DOC.slides.indexOf(c); placeLogos(); commit(); render(); });
  const st = $(".stage", v);
  st.onpointerdown = down; st.onpointermove = move; st.onpointerup = up; st.onpointercancel = up;
  st.ondblclick = () => { const t = $(".insp textarea") || $(".insp .rows input"); if(t && SEL.size === 1){ t.focus(); t.select(); } };
  st.focus({preventScroll: true});
}
function fit(){
  const st = $(".stage"), cv = $(".cv"); if(!st) return;
  const [W, H] = size(), pad = 34, w = st.clientWidth - pad * 2, h = st.clientHeight - pad * 1.4;
  SCALE = Math.max(4, Math.min(w / W, h / H));
  Object.assign(cv.style, {width: W * SCALE + "px", height: H * SCALE + "px", left: (st.clientWidth - W * SCALE) / 2 + "px", top: Math.max(10, (st.clientHeight - H * SCALE) / 2 - 4) + "px"});
  cv.style.setProperty("--g", SCALE + "px");
}
addEventListener("resize", () => { if(VIEW === "edit"){ fit(); paint(); } });

const bbox = els => { const x = Math.min(...els.map(e => e.x)), y = Math.min(...els.map(e => e.y));
  return {x, y, w: Math.max(...els.map(e => e.x + e.w)) - x, h: Math.max(...els.map(e => e.y + e.h)) - y}; };
const HANDLES = [[0, 0, "nwse"], [.5, 0, "ns"], [1, 0, "nesw"], [0, .5, "ew"], [1, .5, "ew"], [0, 1, "nesw"], [.5, 1, "ns"], [1, 1, "nwse"]];
function paint(){
  const cv = $(".cv"); if(!cv) return;
  const px = v => v * SCALE + "px", s = sel(), one = s.length === 1 ? s[0] : null;
  cv.className = "cv" + (GRID ? " grid" : "");
  let h = svg(cur());
  for(const e of cur().els) if(e.t === "photo") h += `<span class="tag" style="left:${px(e.x + .15)};top:${px(e.y + .15)};max-width:${px(Math.max(.5, e.w - .3))}">${esc(CS.tagName(e.tag))}</span>`;
  h += GUIDES.map(([d, v]) => d === "x" ? `<div class="g" style="left:${px(v)};top:-12px;bottom:-12px;width:1px"></div>` : `<div class="g" style="top:${px(v)};left:-12px;right:-12px;height:1px"></div>`).join("");
  if(s.length > 1) h += s.map(e => `<div class="hov" style="left:${px(e.x)};top:${px(e.y)};width:${px(e.w)};height:${px(e.h)}"></div>`).join("");
  if(s.length){
    const b = bbox(s), hs = one && one.t === "line" ? HANDLES.filter(p => p[0] !== .5 && p[1] !== .5 && (one.h ? one.w ? 1 : p[0] === 0 : p[1] === 0)) : HANDLES;
    h += `<div class="sel" style="left:${px(b.x)};top:${px(b.y)};width:${px(b.w)};height:${px(b.h)}">${hs.map(([x, y, c]) => `<b data-h="${x},${y}" style="left:${x * 100}%;top:${y * 100}%;cursor:${c}-resize"></b>`).join("")}</div>
      <div class="dim" style="left:${px(b.x + b.w / 2)};top:${px(b.y + b.h)};margin-top:9px">${b.w.toFixed(1)} × ${b.h.toFixed(1)} cm</div>`;
  }
  if(DRAG && DRAG.k === "marq"){ const r = DRAG.r; h += `<div class="marq" style="left:${px(r.x)};top:${px(r.y)};width:${px(r.w)};height:${px(r.h)}"></div>`; }
  cv.innerHTML = h;
}
const refreshThumb = () => { const t = $(`.ls .sl[data-i="${CUR}"] .th`); if(t) t.innerHTML = svg(cur()); };
const done = () => { commit(); paint(); refreshThumb(); syncNums(); };

/* ── 끌기 ── */
const at = e => { const r = $(".cv").getBoundingClientRect(); return [(e.clientX - r.left) / SCALE, (e.clientY - r.top) / SCALE]; };
function hit(x, y){
  const L = cur().els, t = 5 / SCALE;
  for(let i = L.length - 1; i >= 0; i--){
    const e = L[i], m = e.t === "line" ? t : 0;
    if(e.mark && !SEL.has(e.id)) continue;             // 넓게 깔려 있어 빈 곳을 누를 때마다 잡힌다 — 오른쪽 칸에서 고른다
    if(x >= e.x - m && x <= e.x + e.w + m && y >= e.y - m && y <= e.y + e.h + m){
      if(e.t === "line" && e.w && e.h && Math.abs((x - e.x) * e.h - (y - e.y) * e.w) / Math.hypot(e.w, e.h) > t) continue;
      return e;
    }
  }
  return null;
}
function down(e){
  if(e.button) return;
  e.currentTarget.focus({preventScroll: true});
  if(document.activeElement !== e.currentTarget && document.activeElement) document.activeElement.blur();
  const [x, y] = at(e), h = e.target.closest("[data-h]");
  e.currentTarget.setPointerCapture(e.pointerId);
  if(h){ const s = sel(); DRAG = {k: "size", h: h.dataset.h.split(",").map(Number), x, y, b: bbox(s), from: clone(s)}; return; }
  let t = hit(x, y);
  // 고른 것 위에서 누르면 위에 다른 칸이 있어도 고른 것을 옮긴다
  const inSel = SEL.size && sel().some(o => x >= o.x && x <= o.x + o.w && y >= o.y && y <= o.y + o.h);
  if(e.shiftKey || e.ctrlKey || e.metaKey){ if(t){ SEL.has(t.id) ? SEL.delete(t.id) : SEL.add(t.id); paint(); panel(); } if(!t) DRAG = {k: "marq", x, y, r: {x, y, w: 0, h: 0}, add: new Set(SEL)}; return; }
  if(!t){ SEL.clear(); DRAG = {k: "marq", x, y, r: {x, y, w: 0, h: 0}, add: new Set()}; paint(); panel(); return; }
  if(!(inSel && SEL.size > 1) && !SEL.has(t.id)){ SEL = new Set([t.id]); panel(); }
  DRAG = {k: "move", x, y, b: bbox(sel()), from: clone(sel()), click: t.id}; paint();
}
/* 맞출 선 — 다른 칸과 슬라이드의 양 끝 · 가운데 */
function lines(){
  const [W, H] = size(), X = [0, W / 2, W], Y = [0, H / 2, H];
  for(const e of cur().els) if(!SEL.has(e.id)){ X.push(e.x, e.x + e.w / 2, e.x + e.w); Y.push(e.y, e.y + e.h / 2, e.y + e.h); }
  return {X, Y};
}
function near(vals, targets){
  let best = null; const lim = SNAP_PX / SCALE;
  for(const v of vals) for(const t of targets){ const d = t - v; if(Math.abs(d) < lim && (!best || Math.abs(d) < Math.abs(best.d) - 1e-6)) best = {d, t}; }
  return best;
}
function move(e){
  if(!DRAG) return;
  const [x, y] = at(e); let dx = x - DRAG.x, dy = y - DRAG.y;
  const snap = SNAP && !e.altKey; GUIDES = [];
  if(DRAG.k === "marq"){
    DRAG.r = {x: Math.min(x, DRAG.x), y: Math.min(y, DRAG.y), w: Math.abs(dx), h: Math.abs(dy)};
    SEL = new Set([...DRAG.add, ...cur().els.filter(o => !o.mark && o.x < DRAG.r.x + DRAG.r.w && DRAG.r.x < o.x + o.w && o.y < DRAG.r.y + DRAG.r.h && DRAG.r.y < o.y + o.h).map(o => o.id)]);
    DRAG.moved = true; return paint();
  }
  if(!DRAG.moved && Math.hypot(dx, dy) * SCALE < 3) return;
  DRAG.moved = true;
  const b = DRAG.b;
  if(DRAG.k === "move"){
    if(e.shiftKey) Math.abs(dx) > Math.abs(dy) ? dy = 0 : dx = 0;
    if(GRID && snap){ dx = Math.round((b.x + dx) * 2) / 2 - b.x; dy = Math.round((b.y + dy) * 2) / 2 - b.y; }
    else if(snap){
      const L = lines(), sx = near([b.x + dx, b.x + dx + b.w / 2, b.x + dx + b.w], L.X), sy = near([b.y + dy, b.y + dy + b.h / 2, b.y + dy + b.h], L.Y);
      if(sx){ dx += sx.d; GUIDES.push(["x", sx.t]); } if(sy){ dy += sy.d; GUIDES.push(["y", sy.t]); }
    }
    for(const o of DRAG.from){ const t = cur().els.find(q => q.id === o.id); t.x = round(o.x + dx); t.y = round(o.y + dy); if(t.t === "logo") t.auto = false; }
  }else{
    const [hx, hy] = DRAG.h, one = DRAG.from.length === 1 ? DRAG.from[0] : null;
    let l = b.x, r = b.x + b.w, t = b.y, m = b.y + b.h;
    if(hx === 0) l += dx; if(hx === 1) r += dx; if(hy === 0) t += dy; if(hy === 1) m += dy;
    const L = snap ? lines() : null;
    if(L && hx !== .5){ const s = near([hx ? r : l], L.X); if(s){ hx ? r += s.d : l += s.d; GUIDES.push(["x", s.t]); } }
    if(L && hy !== .5){ const s = near([hy ? m : t], L.Y); if(s){ hy ? m += s.d : t += s.d; GUIDES.push(["y", s.t]); } }
    const line = one && one.t === "line", mn = line ? 0 : MIN;
    if(r - l < mn) hx ? r = l + mn : l = r - mn; if(m - t < mn) hy ? m = t + mn : t = m - mn;
    if(line){ if(!one.h){ t = b.y; m = b.y; } if(!one.w){ l = b.x; r = b.x; } }
    // 사진 칸은 모서리로 끌 때 비율을 지킨다. Shift 는 그 반대 — 사진은 자유롭게, 나머지는 고정
    const lock = hx !== .5 && hy !== .5 && b.h && b.w && !line && ((one && (one.t === "photo" || one.t === "logo") && one.ratio !== "free") !== e.shiftKey);
    if(lock){ const k = Math.max((r - l) / b.w, (m - t) / b.h); if(hx) r = l + b.w * k; else l = r - b.w * k; if(hy) m = t + b.h * k; else t = m - b.h * k; GUIDES = []; }
    const kx = b.w ? (r - l) / b.w : 1, ky = b.h ? (m - t) / b.h : 1;
    for(const o of DRAG.from){ const q = cur().els.find(z => z.id === o.id);
      q.x = round(l + (o.x - b.x) * kx); q.y = round(t + (o.y - b.y) * ky); q.w = round(o.w * kx); q.h = round(o.h * ky); if(q.t === "logo") q.auto = false; }
  }
  paint(); syncNums();
}
function up(){
  if(!DRAG) return; const d = DRAG; DRAG = null; GUIDES = [];
  if(d.k === "marq"){ paint(); panel(); return; }
  if(!d.moved && d.k === "move" && SEL.size > 1){ SEL = new Set([d.click]); panel(); }
  if(d.moved){ done(); panel(); } else paint();
}

/* ── 자판 ── */
addEventListener("keydown", e => {
  if(VIEW !== "edit" || $("#dlg").open) return;
  const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName), k = e.key.toLowerCase(), mod = e.ctrlKey || e.metaKey;
  if(mod && k === "z" && !typing){ e.preventDefault(); return e.shiftKey ? redo() : undo(); }
  if(mod && k === "y" && !typing){ e.preventDefault(); return redo(); }
  if(mod && k === "s"){ e.preventDefault(); return save(); }
  if(typing){ if(e.key === "Escape") document.activeElement.blur(); return; }
  if(mod && k === "a"){ e.preventDefault(); SEL = new Set(cur().els.map(o => o.id)); paint(); return panel(); }
  if(mod && k === "v" && CLIP.length){ e.preventDefault(); return paste(CLIP); }
  if(!SEL.size) return;
  if(mod && (k === "c" || k === "x")){ CLIP = clone(sel()); if(k === "x") remove(); return; }
  if(mod && k === "d"){ e.preventDefault(); return paste(sel()); }
  if(e.key === "Delete" || e.key === "Backspace"){ e.preventDefault(); return remove(); }
  if(e.key === "Escape"){ SEL.clear(); paint(); return panel(); }
  const d = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]}[e.key];
  if(d){ e.preventDefault(); const s = e.shiftKey ? 1 : .1; for(const o of sel()){ o.x = round(o.x + d[0] * s); o.y = round(o.y + d[1] * s); if(o.t === "logo") o.auto = false; } done(); }
});
function paste(els){
  const add = clone(els).map(e => ({...e, id: nid(), x: round(e.x + .6), y: round(e.y + .6), ...(e.t === "logo" ? {auto: false} : {})}));
  cur().els.push(...add); SEL = new Set(add.map(e => e.id)); done(); panel();
}
function remove(){
  if(sel().some(e => e.t === "logo" && !e.mark)) cur().nologo = true;
  if(sel().some(e => e.mark)) cur().nomark = true;
  cur().els = cur().els.filter(e => !SEL.has(e.id)); SEL.clear(); placeLogos(); done(); panel();
}

/* ── 더하기 ── */
function addEl(t){
  const [W, H] = size(), id = nid(), c = (w, h) => ({x: round((W - w) / 2), y: round((H - h) / 2), w, h});
  if(t === "logo"){
    const ar = LOGO_AR.light || LOGO_AR.dark;
    if(!ar) return upload("#f-png", async f => { if(await sendLogo("light", f)){ DOC.logo.on = true; placeLogos(); commit(); addEl("logo"); } });
    delete cur().nologo; const b = logoSpot(cur(), ar);
    cur().els = cur().els.filter(e => !(e.t === "logo" && e.auto && !e.mark));
    cur().els.push({id, t, ...(b || c(5, 5 / ar)), auto: false});
  }else{
    const have = new Set(cur().els.map(e => e.tag)), free = IO_TAGS.find(x => !have.has(x)) || "x.사진";
    cur().els.push({id, t, ...{photo: {...c(8, 6), tag: free}, text: {...c(8, 1.2), text: "글", pt: 20, color: "ink", align: "l", b: false}, rect: {...c(7, 4), fill: "panel"},
      line: {...c(8, 0), color: "line", lw: 1}, table: {...c(14, 4), rows: [["", "", ""], ["", "", ""], ["", "", ""]], cols: [.34, .33, .33], pt: 16, color: "ink", head: "panel"}}[t]});
  }
  SEL = new Set([id]); done(); panel();
  if(t === "text"){ const a = $(".insp textarea"); a.focus(); a.select(); }
}
async function addSlide(){
  const all = DOC.sections.flatMap(s => layoutsOf(s.key).filter(l => l.id !== "blank").map(l => ({s, l})));
  const d = $("#dlg"), [W, H] = size();
  d.innerHTML = `<div class="dl"><h3>장 추가</h3><div class="b igrid" style="--ar:${W}/${H};width:min(1100px,86vw)"><button class="card" data-n="-1"><span class="th own">빈 장</span></button>${all.map(({l}, i) => `<button class="card" data-n="${i}"><span class="th">${svg(l.slides[0])}</span><span class="nm">${esc(l.name)}</span></button>`).join("")}</div><div class="e"><button class="btn" data-x>취소</button></div></div>`;
  d.onclose = null; d.onkeydown = null; d.onchange = null; d.showModal();
  d.onclick = e => {
    if(e.target.closest("[data-x]")) return d.close();
    const b = e.target.closest("[data-n]"); if(!b) return; const n = +b.dataset.n, near = cur();
    const add = n < 0 ? [{section: near.section, name: "빈 장", by: "", layout: "", use: near.use, els: []}] : made(all[n].s.key, all[n].l);
    DOC.slides.splice(CUR + 1, 0, ...add); CUR++; SEL.clear(); d.close(); placeLogos(); commit(); render();
  };
}

/* ── 오른쪽 칸 ── */
const btns = (k, v, list) => `<div class="op">${list.map(([x, t]) => `<button data-set="${k}" data-v="${esc(x)}" class="${String(v) === String(x) ? "on" : ""}">${t}</button>`).join("")}</div>`;
const nums = b => `<h4>위치 · 크기 (cm)</h4><div class="f">${[["x", "X"], ["y", "Y"], ["w", "W"], ["h", "H"]].map(([k, t]) => `<label><em>${t}</em><input type="number" step="0.1" data-n="${k}" value="${b[k].toFixed(2).replace(/\.?0+$/, "")}"></label>`).join("")}</div>`;
const swatch = (k, v, none) => `<div class="sw">${none ? `<button data-set="${k}" data-v="" title="없음" class="${v ? "" : "on"}">∅</button>` : ""}${["ink", "accent", "line", "panel", "bg"].map(c => `<button data-set="${k}" data-v="${c}" class="${v === c ? "on" : ""}" style="background:#${pal()[c]}" title="${{ink: "글자색", accent: "강조색", line: "선", panel: "바탕", bg: "배경"}[c]}"></button>`).join("")}
  <label class="${/^#?[0-9A-F]{6}$/i.test(v || "") ? "on" : ""}" style="${/^#?[0-9A-F]{6}$/i.test(v || "") ? `background:#${v.replace("#", "")};color:transparent` : ""}">+<input type="color" data-c="${k}" value="#${(pal()[v] || v || "000000").replace("#", "")}"></label></div>`;
const range = (k, v, max, unit) => `<div class="rg"><input type="range" min="0" max="${max}" step="1" data-r="${k}" value="${v}"><span>${v}${unit}</span></div>`;
const order = `<h4>순서</h4><div class="op"><button data-do="front">맨 앞</button><button data-do="back">맨 뒤</button></div><div class="btns"><button class="lk" data-do="dup">복제</button><button class="rd" data-do="del">삭제</button></div>`;
function panel(){
  const p = $(".insp"); if(!p) return;
  const s = sel(), e = s.length === 1 ? s[0] : null, sl = cur();
  if(!s.length){
    p.innerHTML = `<h3>${esc((secOf(sl.section) || {}).name || "장")}</h3><h4>항목</h4><select class="in" data-sl="section">${DOC.sections.map(x => `<option value="${esc(x.key)}" ${x.key === sl.section ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select>
      <h4>넣는 때</h4><select class="in" data-sl="use">${[["first", "초진"], ["visit", "내원마다"], ["optional", "사진이 있을 때"]].map(([v, t]) => `<option value="${v}" ${v === sl.use ? "selected" : ""}>${t}</option>`).join("")}</select>
      <h4>이 장 배경</h4>${swatch("bg", sl.bg || "", true)}
      <h4>날짜</h4>${dateSel()}<h4>차수</h4>${btns("@visit", DOC.label.visit, [["num", "1, 2, 3"], ["letter", "A, B, C"], ["none", "없음"]])}
      <div class="btns">${Object.keys(LOGOS).length ? `<button class="lk" data-do="mark">${sl.els.some(x => x.mark) ? "워터마크" : "워터마크 넣기"}</button>` : ""}${sl.nologo ? `<button class="lk" data-do="logo">로고 넣기</button>` : ""}<button class="lk" data-do="dupslide">장 복제</button>${DOC.slides.length > 1 ? `<button class="rd" data-do="delslide">장 삭제</button>` : ""}</div>`;
  }else if(!e){
    p.innerHTML = `<h3>${s.length}개</h3>${nums(bbox(s))}<h4>맞춤</h4><div class="op">${[["l", "왼쪽"], ["cx", "가운데"], ["r", "오른쪽"]].map(([k, t]) => `<button data-al="${k}">${t}</button>`).join("")}</div><div class="op" style="margin-top:6px">${[["t", "위"], ["cy", "중간"], ["b", "아래"]].map(([k, t]) => `<button data-al="${k}">${t}</button>`).join("")}</div>
      ${s.length > 2 ? `<h4>간격 같게</h4><div class="op"><button data-al="dx">가로</button><button data-al="dy">세로</button></div>` : ""}<h4>크기 같게</h4><div class="op"><button data-al="same">첫 칸처럼</button></div>${order}`;
  }else{
    const own = e.tag && !IO_TAGS.includes(e.tag) && !/^(first\.)?(face\.\d|x\.)/.test(e.tag);
    const opts = [["구내", IO_TAGS], ["얼굴", [...Array(9)].map((_, i) => `face.${i + 1}`)], ["방사선 · 기타", XRAY.map(x => "x." + x)], ["초진 때 사진", [...IO_TAGS.map(t => "first." + t), "first.x.파노라마", "first.x.세팔로"]]];
    const known = opts.some(([, l]) => l.includes(e.tag));
    p.innerHTML = `<h3>${e.mark ? "워터마크" : ONE[e.t]}</h3>` + ({
      photo: () => `<h4>태그</h4><select class="in" data-tag>${known || own ? "" : `<option selected value="${esc(e.tag)}">${esc(CS.tagName(e.tag))}</option>`}${opts.map(([g, l]) => `<optgroup label="${g}">${l.map(t => `<option value="${esc(t)}" ${t === e.tag ? "selected" : ""}>${esc(CS.tagName(t))}</option>`).join("")}</optgroup>`).join("")}<option value="+">+ 새 태그</option></select>
        ${nums(e)}<h4>비율</h4><div class="op">${[["4:3", 4 / 3], ["3:4", .75], ["1:1", 1]].map(([t, k]) => `<button data-ar="${k}" class="${Math.abs(e.w / e.h - k) < .01 ? "on" : ""}">${t}</button>`).join("")}<button data-free class="${[4 / 3, .75, 1].some(k => Math.abs(e.w / e.h - k) < .01) ? "" : "on"}">자유</button></div>
        ${/^(first\.)?x\./.test(e.tag) ? `<h4>사진 맞춤</h4>${btns("fit", e.fit || "fill", [["fill", "채우기"], ["whole", "전체 보기"]])}` : ""}
        <h4>모서리</h4>${range("r", e.r || 0, 50, "")}<h4>테두리</h4>${btns("bw", e.bw || 0, [["0", "없음"], ["1", "얇게"], ["3", "굵게"]])}${e.bw ? `<h4>테두리 색</h4>${swatch("bc", e.bc || "line")}` : ""}`,
      text: () => `<h4>내용</h4><textarea class="in" data-text placeholder="${e.memo ? "메모" : ""}">${esc(e.text || "")}</textarea><div class="tk">${TOKENS.map(([k, t]) => `<button data-tok="${k}">${t}</button>`).join("")}</div>
        ${/\{(first_)?date\}/.test(e.text) ? `<h4>날짜</h4>${dateSel()}` : ""}${/\{visit\}/.test(e.text) ? `<h4>차수</h4>${btns("@visit", DOC.label.visit, [["num", "1, 2, 3"], ["letter", "A, B, C"], ["none", "없음"]])}` : ""}
        ${nums(e)}${fontBox(e)}<h4>정렬</h4>${btns("align", e.align || "l", [["l", "왼쪽"], ["c", "가운데"], ["r", "오른쪽"]])}<h4>바탕</h4>${swatch("fill", e.fill || "", true)}`,
      rect: () => `${nums(e)}<h4>색</h4>${swatch("fill", e.fill || "", true)}<h4>모서리</h4>${range("r", e.r || 0, 50, "")}<h4>테두리</h4>${btns("bw", e.bw || 0, [["0", "없음"], ["1", "얇게"], ["3", "굵게"]])}${e.bw ? `<h4>테두리 색</h4>${swatch("bc", e.bc || "line")}` : ""}`,
      line: () => `${nums(e)}<h4>방향</h4><div class="op"><button data-dir="h" class="${e.h ? "" : "on"}">가로</button><button data-dir="v" class="${e.w ? "" : "on"}">세로</button><button data-dir="d" class="${e.w && e.h ? "on" : ""}">대각선</button></div><h4>굵기</h4>${btns("lw", e.lw == null ? .75 : e.lw, [["0.75", "얇게"], ["1.5", "보통"], ["3", "굵게"]])}<h4>색</h4>${swatch("color", e.color || "ink")}`,
      table: () => `<h4>내용</h4><div class="rows">${e.rows.map((r, i) => `<div>${r.map((c, j) => `<input data-cell="${i},${j}" value="${esc(c)}">`).join("")}</div>`).join("")}</div><div class="btns" style="margin-top:9px"><button class="lk" data-tb="r+">+ 행</button><button class="lk" data-tb="c+">+ 열</button><button class="rd" data-tb="r-">− 행</button><button class="rd" data-tb="c-">− 열</button></div>${nums(e)}${fontBox(e)}<h4>첫 행 바탕</h4>${swatch("head", e.head || "", true)}`,
      logo: () => `<h4>파일</h4><button class="in" data-do="logofile" style="justify-content:space-between">${LOGOS.light || LOGOS.dark ? `<img src="${LOGOS.light || LOGOS.dark}" alt="" style="height:20px;max-width:110px;object-fit:contain">` : "PNG"}<span class="lk">변경</span></button>${nums(e)}
        <h4>빠른 위치</h4><div class="op">${[["tl", "좌상"], ["tr", "우상"], ["bl", "좌하"], ["br", "우하"], ["cc", "가운데"]].map(([k, t]) => `<button data-lp="${k}">${t}</button>`).join("")}</div><div class="op" style="margin-top:6px"><button data-do="auto" class="${e.auto ? "on" : ""}">자동 위치</button></div>
        <h4>투명도</h4>${range("op", e.op == null ? 100 : e.op, 100, "%")}<h4>바탕</h4>${swatch("fill", e.fill || "", true)}<h4>적용</h4><div class="op"><button data-do="logoall">모든 장에 이 자리로</button></div>`,
    }[e.t])() + order;
  }
}
const dateSel = () => `<select class="in" data-date>${DATES.map(f => `<option value="${f}" ${DOC.label.date === f ? "selected" : ""}>${CS.date([2026, 9, 6], f)}</option>`).join("")}${DATES.includes(DOC.label.date) ? "" : `<option selected value="${esc(DOC.label.date)}">${esc(CS.date([2026, 9, 6], DOC.label.date))}</option>`}<option value="+">직접 입력</option></select>`;
const fontBox = e => `<h4>글꼴</h4><input class="in" list="fonts" data-font value="${esc(e.font || "")}" placeholder="맑은 고딕"><datalist id="fonts">${FONTS.map(f => `<option value="${f}">`).join("")}</datalist>
  <div class="f" style="margin-top:7px"><label><em>pt</em><input type="number" min="4" max="200" data-pt value="${e.pt}"></label><div class="op"><button data-tg="b" class="${e.b ? "on" : ""}" style="font-weight:800">B</button><button data-tg="i" class="${e.i ? "on" : ""}" style="font-style:italic">I</button></div></div><h4>색</h4>${swatch("color", e.color || "ink")}`;
/* 끄는 동안 숫자만 따라간다 — 칸을 다시 그리면 입력하던 자리를 잃는다 */
function syncNums(){
  const s = sel(); if(!s.length) return; const b = s.length === 1 ? s[0] : bbox(s);
  $$(".insp [data-n]").forEach(i => { if(i !== document.activeElement) i.value = b[i.dataset.n].toFixed(2).replace(/\.?0+$/, ""); });
}
const NUMERIC = new Set(["bw", "lw"]);
function setAll(k, v){
  if(k === "@visit"){ DOC.label.visit = v; }
  else if(!SEL.size){ if(v) cur()[k] = v; else delete cur()[k]; }
  else for(const e of sel()) e[k] = NUMERIC.has(k) ? +v : v === "" ? null : v;
  done(); if(k === "@visit") $$(".ls .sl .th").forEach((t, i) => t.innerHTML = svg(DOC.slides[i])); panel();
}
document.addEventListener("click", async ev => {
  if(VIEW !== "edit") return; const b = ev.target.closest(".insp button"); if(!b) return;
  const d = b.dataset, e = sel()[0], [W, H] = size();
  if(d.set) return setAll(d.set, d.v);
  if(d.tg){ e[d.tg] = !e[d.tg]; done(); return panel(); }
  if(d.ar){ const k = +d.ar; e.h = round(e.w / k); if(e.h > H){ e.h = H; e.w = round(H * k); } delete e.ratio; done(); return panel(); }
  if("free" in d){ e.ratio = "free"; toast("모서리를 끌어 자유롭게"); return; }
  if(d.tok){ const t = $(".insp textarea"), i = t.selectionStart; t.setRangeText(`{${d.tok}}`, i, t.selectionEnd, "end"); e.text = t.value; e.memo = false; t.focus(); done(); const at = t.selectionStart; panel(); const n = $(".insp textarea"); n.focus(); n.setSelectionRange(at, at); return; }
  if(d.dir){ const n = Math.max(e.w, e.h, 1); e.w = d.dir === "v" ? 0 : n; e.h = d.dir === "h" ? 0 : n; done(); return panel(); }
  if(d.tb){ const r = e.rows, n = r[0].length, rh = e.h / r.length;
    if(d.tb === "r+"){ r.push(Array(n).fill("")); e.h = round(e.h + rh); } if(d.tb === "r-" && r.length > 1){ r.pop(); e.h = round(e.h - rh); }
    if(d.tb === "c+") r.forEach(x => x.push("")); if(d.tb === "c-" && n > 1) r.forEach(x => x.pop());
    e.cols = Array(r[0].length).fill(1 / r[0].length); done(); return panel(); }
  if(d.lp){ const m = .45; e.x = round(d.lp === "cc" ? (W - e.w) / 2 : d.lp[1] === "l" ? m : W - m - e.w); e.y = round(d.lp === "cc" ? (H - e.h) / 2 : d.lp[0] === "t" ? m : H - m - e.h); e.auto = false; done(); return panel(); }
  if(d.al){ align(d.al); done(); return panel(); }
  if(!d.do) return;
  const s = sel(), L = cur().els;
  if(d.do === "front"){ cur().els = [...L.filter(x => !SEL.has(x.id)), ...s]; done(); }
  if(d.do === "back"){ cur().els = [...s, ...L.filter(x => !SEL.has(x.id))]; done(); }
  if(d.do === "dup") paste(s);
  if(d.do === "del") remove();
  if(d.do === "dupslide"){ const c = clone(cur()); c.els.forEach(x => x.id = nid()); DOC.slides.splice(++CUR, 0, c); commit(); render(); }
  if(d.do === "delslide"){ DOC.slides.splice(CUR, 1); CUR = Math.max(0, CUR - 1); SEL.clear(); placeLogos(); commit(); render(); }
  if(d.do === "logo"){ delete cur().nologo; DOC.logo.on = true; placeLogos(); commit(); render(); }
  if(d.do === "mark"){
    let m = L.find(x => x.mark);
    if(!m){ m = markEl(LOGO_AR.light || LOGO_AR.dark); m.auto = !!DOC.logo.mark; delete cur().nomark; L.unshift(m); }
    SEL = new Set([m.id]); done(); panel();
  }
  if(d.do === "auto" && e.mark){ Object.assign(e, markEl(LOGO_AR.light || LOGO_AR.dark, e.op), {id: e.id}); done(); return panel(); }
  if(d.do === "auto"){ cur().els = L.filter(x => x.t !== "logo" || x.mark); SEL.clear(); delete cur().nologo; DOC.logo.on = true; DOC.logo.pos = "auto"; placeLogos(); const g = cur().els.find(x => x.t === "logo" && !x.mark); if(g) SEL.add(g.id); else toast("빈 자리 없음"); done(); panel(); }
  if(d.do === "logofile") upload("#f-png", async f => { if(await sendLogo("light", f)){ placeLogos(); commit(); render(); } });
  if(d.do === "logoall"){ for(const x of DOC.slides) if(x !== cur()){ x.els = x.els.filter(q => q.t !== "logo" || !!q.mark !== !!e.mark); delete x[e.mark ? "nomark" : "nologo"]; x.els[e.mark ? "unshift" : "push"]({...clone(e), id: nid(), auto: false}); } if(e.mark) DOC.logo.mark = DOC.logo.mark || e.op; else DOC.logo.on = true; commit(); render(); toast("적용됨"); }
});
function align(k){
  const s = sel(), b = bbox(s);
  for(const e of s){
    if(k === "l") e.x = b.x; if(k === "r") e.x = b.x + b.w - e.w; if(k === "cx") e.x = b.x + (b.w - e.w) / 2;
    if(k === "t") e.y = b.y; if(k === "b") e.y = b.y + b.h - e.h; if(k === "cy") e.y = b.y + (b.h - e.h) / 2;
    if(k === "same"){ e.w = s[0].w; e.h = s[0].h; }
  }
  if(k === "dx" || k === "dy"){ const p = k === "dx" ? "x" : "y", z = k === "dx" ? "w" : "h", o = [...s].sort((a, c) => a[p] - c[p]);
    const gap = (b[z] - o.reduce((a, e) => a + e[z], 0)) / (o.length - 1); let at = b[p]; for(const e of o){ e[p] = at; at += e[z] + gap; } }
  for(const e of s) for(const q of ["x", "y", "w", "h"]) e[q] = round(e[q]);
}
document.addEventListener("input", ev => {
  if(VIEW !== "edit" || !ev.target.closest(".insp")) return; const t = ev.target, d = t.dataset, e = sel()[0];
  if("text" in d){ e.text = t.value; e.memo = !t.value; paint(); }
  else if(d.r){ for(const x of sel()) x[d.r] = +t.value; t.nextElementSibling.textContent = t.value + (d.r === "op" ? "%" : ""); paint(); }
  else if(d.cell){ const [i, j] = d.cell.split(","); e.rows[i][j] = t.value; paint(); }
  else if("pt" in d && +t.value >= 1){ e.pt = Math.min(400, +t.value); paint(); }
});
document.addEventListener("change", async ev => {
  if(VIEW !== "edit" || !ev.target.closest(".insp")) return; const t = ev.target, d = t.dataset, s = sel(), e = s[0];
  if(d.n){
    const v = parseFloat(t.value); if(!isFinite(v) || Math.abs(v) > 100) return syncNums();
    if(s.length === 1){ e[d.n] = "wh".includes(d.n) ? Math.max(e.t === "line" ? 0 : MIN, v) : v; if(e.t === "logo") e.auto = false; }
    else{ const b = bbox(s), k = d.n; if("xy".includes(k)) for(const o of s) o[k] = round(o[k] + v - b[k]);
      else{ const p = k === "w" ? "x" : "y", f = Math.max(MIN, v) / (b[k] || 1); for(const o of s){ o[p] = round(b[p] + (o[p] - b[p]) * f); o[k] = round(o[k] * f); } } }
    done();
  }
  else if("tag" in d){
    if(t.value === "+"){ const r = await ask("새 태그", `<input class="in" name="n" maxlength="24" style="width:300px" placeholder="이름" required>`); if(r && r.n.trim()) e.tag = "x." + r.n.trim(); }
    else e.tag = t.value;
    if(/^(first\.)?x\./.test(e.tag) && !e.fit) e.fit = "whole"; done(); panel();
  }
  else if("date" in d){
    if(t.value === "+"){ const r = await ask("날짜 표기", `<input class="in" name="n" maxlength="30" style="width:300px" value="${esc(DOC.label.date)}" required><p style="color:var(--ink3);margin:8px 0 0;font-size:13px">yyyy yy mm dd m d</p>`); if(r && r.n.trim()) DOC.label.date = r.n.trim(); }
    else DOC.label.date = t.value;
    commit(); render();
  }
  else if(d.sl){ cur()[d.sl] = t.value; if(d.sl === "section") cur().use = secOf(t.value).use; commit(); render(); }
  else if(d.c) setAll(d.c, t.value.slice(1).toUpperCase());
  else if("font" in d){ e.font = t.value.trim(); done(); }
  else if("pt" in d || "text" in d || d.cell || d.r) done();
});
