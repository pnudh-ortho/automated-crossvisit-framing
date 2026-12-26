"use strict";
let SESSION = null;
/* Fastest Lap — 환자를 고른 뒤 **PPT 없이 사진만** 남기는 진행 방식.
   켜면 사진 넣는 칸이 좌우로 갈리고(기준·오늘), 저장이 덱을 만들지 않는다.
   화면을 그리는 쪽은 fast.js 에 있고, 여기에는 갈림길만 둔다 — 그래야 본편
   코드가 그대로 남아 fastest_lap 브랜치로 cherry-pick 이 계속 흐른다. */
let FAST = false;
/* 인라인 SVG 아이콘 — 이모지는 OS 마다 다르게 보여 쓰지 않는다 */
const ICON = {
  folder: '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>',
  deck: '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16v14H4zM4 9h16"/></svg>',
  warn: '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 9v4M12 17h.01M10.3 3.9 2.6 17a2 2 0 0 0 1.7 3h15.4a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/></svg>',
  bolt: '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M13 2 4 14h7l-1 8 9-12h-7z"/></svg>',
  photo: '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 16 5-5 4 4 3-3 6 6"/><circle cx="16" cy="9" r="1.5"/></svg>',
  file: '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h8l4 4v14H6zM14 3v4h4"/></svg>',
  check: '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 5 5 9-10"/></svg>',
  zoom: '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5M11 8v6M8 11h6"/></svg>',
};
const STEPS = [
  {v:"setup", n:1, nm:"환자 · 사진", code:"Setup & Upload",      st:"",     state:""},
  {v:"pre",   n:2, nm:"자동 분류",   code:"Pre-processing (AI)", st:"", state:""},
  {v:"proc",  n:3, nm:"검수·조정",   code:"Process (User)",      st:"", state:""},
  {v:"fin",   n:4, nm:"저장",       code:"Finalize & Save",     st:"", state:""},
];

/* 사이드바 — 한글이 먼저 읽히고, 라틴 용어가 아래에 남는다 */
const navEl = document.getElementById("nav");
for(const st of STEPS){
  const b = document.createElement("button");
  b.className = "nav"; b.dataset.view = st.v; b.dataset.state = st.state;
  b.innerHTML = `<span class="n">${st.n}</span>` +
    `<span class="top"><span class="nm">${st.nm}</span><span class="st">${st.st}</span></span>` +
    `<span class="code">${st.code}</span>`;
  b.onclick = () => showView(st.v);
  navEl.appendChild(b);
}

/* ══ Process (User): 십자 보드 + 편집기 ═══════════════════════════════════════
   보드에는 각 상자의 대표(0번)만 올라간다 — 슬라이드에 들어갈 그 사진이다. */
/* key = 템플릿의 '자리' 이름, nm = 그 자리에 들어가는 구내 사진, hk = 파일명 순번.
   치과 관례대로 환자의 우측방이 보는 사람 왼쪽 자리(SLOT_LEFT)에 온다. */
const SLOTS = [
  {key:"SLOT_FRONT", nm:"정면", area:"f", hk:1},
  {key:"SLOT_LEFT",  nm:"우측", area:"l", hk:2},
  {key:"SLOT_RIGHT", nm:"좌측", area:"r", hk:3},
  {key:"SLOT_UPPER", nm:"상악", area:"u", hk:4},
  {key:"SLOT_LOWER", nm:"하악", area:"b", hk:5},
];
/* 편집기가 다루는 대상. 보통은 자리(SLOT_*)의 대표 사진이지만, Fastest Lap 의
   얼굴은 자리가 없어 **사진 자체**가 대상이라 열쇠가 `FACE:<사진id>` 로 온다.
   (본편의 얼굴은 케이스 덱의 슬라이드 자리에 매달려 별도 편집기 FED 가 맡는다.) */
const FACE_KEY = "FACE:";
const isFaceKey = k => typeof k === "string" && k.startsWith(FACE_KEY);
/* 추가 작업용 — 슬라이드에 넣지 않고 조정해서 파일로만 저장하는 사진. 얼굴처럼
   **사진 자체**가 대상이라 열쇠가 `EXTRA:<사진id>` 로 오고 구내 편집기를 그대로 쓴다. */
const EXTRA_KEY = "EXTRA:";
const isExtraKey = k => typeof k === "string" && k.startsWith(EXTRA_KEY);
const primaryOf = key => isFaceKey(key)
  ? (STAGED.find(p => p.id === key.slice(FACE_KEY.length)) || null)
  : isExtraKey(key)
  ? (STAGED.find(p => p.id === key.slice(EXTRA_KEY.length)) || null)
  : (REVIEW && REVIEW.bins && REVIEW.bins[key] || [])[0] || null;

const imgCache = new Map();
function getImg(url){
  if(imgCache.has(url)) return imgCache.get(url);
  const pr = new Promise(res => { const im = new Image();
    im.onload = () => res(im); im.onerror = () => res(null); im.src = url; });
  imgCache.set(url, pr); return pr;
}

/* 밝기 — 감마. 서버(crop.gamma_lut)와 **같은 지수**를 쓴다: 2 ** (-눈금/50).

   CSS 의 `filter: brightness()` 는 곱셈이라 조금만 올려도 흰 배경과 치아부터
   날아간다. 감마는 0 과 255 를 고정점으로 남기고 중간톤만 움직이므로, SVG
   feComponentTransfer 로 직접 건다.

   `color-interpolation-filters="sRGB"` 를 빠뜨리면 안 된다 — SVG 필터의 기본값은
   linearRGB 라, 그대로 두면 브라우저가 서버와 다른 공간에서 계산해 미리보기가
   결과물과 어긋난다.

   눈금마다 필터를 **따로** 만들어 두고 다시는 고치지 않는다. 하나를 돌려쓰며
   그리기 사이에 지수를 바꿔 넣으면 어느 그림에 어느 값이 걸릴지 보장되지 않는다.
   눈금이 정수 -50~+50 이라 요소는 많아야 100 개다. */
const brightFilters = new Map();
function brightFilter(v){
  const n = Math.round(clamp(+v || 0, -50, 50));
  if(!n) return "none";
  let id = brightFilters.get(n);
  if(!id){
    const NS = "http://www.w3.org/2000/svg";
    id = "bright" + (n < 0 ? "m" : "p") + Math.abs(n);
    const filt = document.createElementNS(NS, "filter");
    filt.setAttribute("id", id);
    filt.setAttribute("color-interpolation-filters", "sRGB");
    const ct = document.createElementNS(NS, "feComponentTransfer");
    const e = Math.pow(2, -n / 50).toFixed(5);
    for(const nm of ["feFuncR", "feFuncG", "feFuncB"]){
      const fn = document.createElementNS(NS, nm);
      fn.setAttribute("type", "gamma");
      fn.setAttribute("exponent", e);
      ct.appendChild(fn);
    }
    filt.appendChild(ct);
    el("bright-defs").appendChild(filt);
    brightFilters.set(n, id);
  }
  return `url(#${id})`;
}

/* 창을 사진으로 빈틈없이 덮는다 — PPT의 cover-fit과 같은 규약 */
function coverDraw(c, img, W, H){
  const k = Math.max(W / img.width, H / img.height);
  c.drawImage(img, -img.width * k / 2, -img.height * k / 2, img.width * k, img.height * k);
}
/* flipV: 교합면(SLOT_UPPER/LOWER)은 거울로 찍어 사용자가 뒤집어 본다. 원본
   파일은 그대로 두고 여기서만 뒤집는다 — PPT도 같은 방식(a:xfrm/@flipV)이다.
   반전을 사진 쪽(scale/rotate 안쪽)에 걸어야 st의 dx·dy·angle이 화면에서 본
   그대로의 뜻을 유지한다(드래그 아래 = dy 증가, Q/E = 화면 기준 회전). */
function drawComposite(c, W, H, img, st, border, flipV, bright){
  c.clearRect(0, 0, W, H); c.fillStyle = LETTERBOX; c.fillRect(0, 0, W, H);
  if(img){
    // 필터는 save/restore 안에서만 건다 — 레터박스 바탕과 테두리는 손대지 않는다
    c.save(); c.filter = brightFilter(bright);
    c.translate(W / 2 + st.dx, H / 2 + st.dy);
    c.rotate(st.angle * Math.PI / 180); c.scale(st.scale, st.scale);
    if(flipV) c.scale(1, -1);
    coverDraw(c, img, W, H); c.restore();
  }
  if(border){
    c.strokeStyle = "rgba(61,144,240,.65)"; c.lineWidth = 2;
    c.strokeRect(1, 1, W - 2, H - 2);
  }
}

/* 슬롯 창은 세션이 정한다 — 재진이면 그 환자 PPT가 실제로 쓰던 레이아웃이고,
   없을 때만 템플릿 기본값으로 물러난다. 화면·미리보기·PPT가 같은 창을 써야
   에디터에서 맞춘 그림이 슬라이드에서도 그대로 나온다. */
function slotWindow(key){
  if(isFaceKey(key)) return (SESSION && SESSION.face_window) || null;
  if(isExtraKey(key)){    // 사진마다의 창(얼굴이면 3:4)이 먼저, 없으면 구내 창
    const pid = key.slice(EXTRA_KEY.length);
    return (REVIEW && REVIEW.extra_windows && REVIEW.extra_windows[pid])
        || (REVIEW && REVIEW.extra_window) || slotWindow("SLOT_FRONT");
  }
  return (SESSION && SESSION.windows && SESSION.windows[key])
      || (HEALTH && HEALTH.windows && HEALTH.windows[key]) || null;
}
/* 캔버스 크기는 창(cm) × 렌더 배율로 정한다.
   폭을 고정해 버리면 창 크기가 다를 때 캔버스 1px이 렌더 1px과 어긋나고,
   드래그로 만든 dx/dy(렌더 픽셀 단위)를 백엔드가 다르게 해석한다.
   템플릿 창(8.4×6.3cm, 100px/cm)에서는 종전과 같은 840×630이 나온다. */
function canvasSize(key){
  const win = slotWindow(key);
  const ppc = (HEALTH && HEALTH.px_per_cm) || 100;
  if(!win) return {w: 840, h: 630};
  return {w: Math.max(1, Math.round(win.w * ppc)),
          h: Math.max(1, Math.round(win.h * ppc))};
}
/* 이동 조절 바의 범위를 **창의 절반**으로 잡는다 — 사진 가운데를 창 가장자리까지
   밀 수 있다는 뜻이다. 바·값 칸·◀▶ 셋이 이 값을 함께 읽는다.

   전에는 ±200px 고정이었다. 창이 자리마다 다른데(구내 840×630 · 얼굴 840×1120 ·
   케이스 덱은 양식마다) 한 숫자로 맞을 리가 없다: 얼굴 창에서 200px 는 높이의
   18% 라, 원본에서 얼굴이 치우쳐 찍히면 가운데로 옮길 방법이 없었다.

   종전보다 좁아지지는 않게 200 을 하한으로 둔다. */
function setMoveRange(ids, wPx, hPx){
  const put = (id, lim) => { const n = el(id); if(n){ n.min = -lim; n.max = lim; } };
  const x = Math.max(200, Math.round(wPx / 2));
  const y = Math.max(200, Math.round(hPx / 2));
  put(ids[0], x); put(ids[1], x); put(ids[2], y); put(ids[3], y);
}

function fitCanvas(cv, key){
  const {w, h} = canvasSize(key);
  if(cv.width !== w || cv.height !== h){ cv.width = w; cv.height = h; }
  return {w, h};
}

const boardEl = document.getElementById("board"), segEl = document.getElementById("seg");
const slotCanvas = {};
const ED = {slot:null, dx:0, dy:0, scale:1, angle:0, bright:0,
            img:null, drag:false, lx:0, ly:0};

function drawBoard(){
  boardEl.innerHTML = ""; segEl.innerHTML = "";
  // 사용자가 만든 템플릿은 십자가 아닐 수 있다 — 칸을 실제 자리에 놓는다
  const free = !FAST && CASE && CASE.made && SESSION && SESSION.windows;
  boardEl.classList.toggle("free", !!free);
  if(free){ for(const r of (CASE.recall || []).filter(x => x.slide === CASE.main)) boardEl.appendChild(recallCell(r)); }
  for(const k of Object.keys(slotCanvas)) delete slotCanvas[k];
  for(const s of SLOTS){
    const p = primaryOf(s.key);
    if(free && !CASE.main_slots.includes(s.key)) continue;
    const cell = document.createElement("button");
    cell.className = "cell" + (p ? "" : " void");
    cell.style.gridArea = s.area;
    if(free){
      const w = SESSION.windows[s.key], sl = (NOTES && NOTES.slide) || {w: CASE.slide_w, h: CASE.slide_h};
      cell.style.cssText = `left:${w.x / sl.w * 100}%;top:${w.y / sl.h * 100}%;width:${w.w / sl.w * 100}%;height:${w.h / sl.h * 100}%`;
    }
    if(p){
      const cv = document.createElement("canvas");
      fitCanvas(cv, s.key);
      cell.appendChild(cv); slotCanvas[s.key] = cv;
      // 십자뷰에는 이름표도 확률표도 붙이지 않는다. 자리가 곧 이름이고(위 가운데가
      // 상악, 아래 가운데가 하악), 분류가 미덥지 않은지는 검수 화면의 사진 카드와
      // 칸을 고르면 뜨는 편집기 제목에 그대로 적힌다. 판은 사진만 보는 자리다.
      cell.insertAdjacentHTML("beforeend", `<span class="hk">${s.hk}</span>`);
      cell.onclick = () => pick(s.key);
      renderSlot(s.key);
    } else {
      cell.textContent = `${s.nm} 없음`;
    }
    boardEl.appendChild(cell);
  }
  for(const s of SLOTS){
    const g = document.createElement("button");
    g.textContent = s.hk; g.title = s.nm; g.dataset.key = s.key;
    g.disabled = !primaryOf(s.key);
    g.onclick = () => pick(s.key);
    segEl.appendChild(g);
  }
  // Fastest Lap 은 얼굴도 한 장씩 조정한다 — 사진마다 선택기에 칸이 하나 붙는다.
  if(FAST) fastFaceSeg();
  if(ED.slot && primaryOf(ED.slot)) pick(ED.slot);
  else { const f = SLOTS.find(x => primaryOf(x.key)); if(f) pick(f.key); }
  syncBoardShape();    // 판 비율은 그 덱의 슬라이드를 따른다
  if(free){ drawBoardExtras(); drawArt(boardEl, CASE.main); }
  drawNoteOverlay();   // 판을 다시 그리면 오버레이도 날아간다
  drawPeekBadge();     // 배지도 같이 날아간다 — 켜져 있으면 다시 세운다
}

async function renderSlot(key){
  const cv = slotCanvas[key], p = primaryOf(key);
  if(!cv || !p) return;
  const img = await getImg(p.thumb);
  const {w, h} = fitCanvas(cv, key);
  // Tab 대보기 — 이 칸을 직전 차수 그림 **그대로** 채운다. 기준 그림은 이미 창
  // 좌표라 지금 조정값(이동·회전·배율)을 얹지 않는다. 얹으면 기준이 아니게 된다.
  const ctx = cv.getContext("2d");
  if(PEEK.on){
    const ref = await boardRefImg(key);
    if(ref){
      drawComposite(ctx, w, h, ref, {dx:0, dy:0, scale:1, angle:0}, false, false);
      paintGrid(ctx, cv, w, h, slotWindow(key));   // 기준도 같은 창 좌표다
      return;
    }
  }
  // 겹쳐보기가 켜져 있으면 십자뷰의 다섯 슬롯도 전부 아나글리프로 그린다 —
  // 편집 중인 슬롯만 겹쳐 보이면 나머지 넷은 결국 하나씩 열어 봐야 한다.
  if(OV.on){
    const ref = await boardRefImg(key);
    if(ref){
      drawAnaglyph(ctx, w, h, ref, img, p.editor, p.flip_v);
      paintGrid(ctx, cv, w, h, slotWindow(key));
      return;
    }
  }
  drawComposite(ctx, w, h, img, p.editor, false, p.flip_v, p.brightness);
  paintGrid(ctx, cv, w, h, slotWindow(key));
}

/* 슬롯의 기준영상 — 고른 차수를 **다섯 칸 모두**에 적용한다.
   한 칸만 바뀌면 나머지 넷은 다른 차수와 겹쳐 보이게 되어, 무엇과 비교하고
   있는지가 칸마다 달라진다. 그 차수가 없는 칸만 그 칸의 마지막 차수로 물러난다. */
async function boardRefImg(slot){
  const list = OV.list[slot] || [];
  if(!list.length || !SESSION) return null;
  const visit = (OV.visit && list.includes(OV.visit))
              ? OV.visit : list[list.length - 1];
  const c = OV.board[slot];
  if(c && c.visit === visit) return c.img;
  let img = null;
  try{
    img = await getImg(
      `/api/reference/${SESSION.session_id}/${slot}?visit=${visit}`);
  }catch(e){ img = null; }
  OV.board[slot] = {visit, img};
  return img;
}

/* ── 직전 차수 대보기 (Tab) ─────────────────────────────────────────────────
   조정하다 보면 "직전 차수는 어땠더라"를 계속 묻게 된다. 겹쳐보기(아나글리프)는
   **어긋난 곳을 짚는** 도구고, 구도 자체를 눈으로 대보려면 그 차수 그림을 그대로
   봐야 한다. 그래서 십자뷰 다섯 칸만 직전 차수로 바꾸고 **편집기는 지금 사진을
   그대로 둔다** — 조정하는 손과 대보는 눈이 서로를 가리지 않게. */
const PEEK = {on: false, timer: null};

/* 크게 보기 — 지금 조정 중인 사진 한 장만 판 자리에 크게 놓는다.

   **새 창을 띄우지 않는다.** 편집 캔버스 요소를 그 자리로 **옮긴다** — 그림도
   드래그·휠 핸들러도 요소에 붙어 있으므로 그대로 따라오고, 편집기가 두 벌이 되지
   않는다. 오른쪽 슬라이더는 제자리에 남는다.

   크게 보는 이유는 결국 직전 차수와 대보기인데, 나란히 놓고 눈을 옮기는 것보다
   **같은 자리에서 깜빡이는** 편이 어긋난 곳을 훨씬 잘 잡아낸다. 그래서 이 상태의
   Tab 은 다섯 칸이 아니라 **이 큰 사진 한 장**을 직전 차수로 바꾼다. 두 모드에서
   Tab 의 뜻은 하나다 — "지금 보고 있는 것을 직전 차수로". */
/* `face` 는 **얼굴을 세우느라** 판 자리를 쓰고 있다는 표시다. 사람이 Space 로
   켠 크게 보기와 구분해야, 슬롯으로 돌아갈 때 사람이 켠 것까지 끄지 않는다. */
const ZOOM = {on: false, face: false};

/* 판을 감싼 칸. 캔버스를 여기에 넣는다 — 판(.board) 안이 아니다.
   drawBoard 가 판의 내용을 통째로 비우므로, 안에 두면 다시 그릴 때 사라진다. */
const zoomHost = () => boardEl && boardEl.parentElement;

function toggleZoom(){
  if(!ZOOM.on && !ED.slot) return;            // 고른 자리가 없으면 크게 볼 것도 없다
  ZOOM.on = !ZOOM.on;
  const cv = el("ed-canvas"), host = zoomHost();
  if(!cv || !host){ ZOOM.on = false; return; }
  if(ZOOM.on){
    host.appendChild(cv);
    cv.classList.add("zoom");
    boardEl.hidden = true;
    el("ed-fit").hidden = true;        // 빈 칸이 도크에 남지 않게
  }else{
    el("ed-fit").hidden = false;
    el("ed-fit").appendChild(cv);      // 제자리 = 캔버스를 감싸는 칸 안
    cv.classList.remove("zoom");
    boardEl.hidden = TAB === "extra";  // 추가 작업용에는 십자뷰 판이 없다 — 접어도 무대는 비워 둔다
    ZOOM.face = false;                 // 사람이 껐다 — 얼굴 때문이었다는 표시도 내린다
  }
  drawPeekBadge();
  renderEditor();
  if(!ZOOM.on) redrawBoardSlots();            // 판으로 돌아왔으니 다섯 칸을 다시
}

function exitZoom(){
  if(ZOOM.on) toggleZoom();
}

/* 어느 차수를 대볼까 — 겹쳐보기에서 고른 차수를 그대로 따른다.
   둘이 서로 다른 차수를 가리키면 무엇과 비교 중인지 알 수 없다. */
function peekVisit(){
  const lists = Object.values(OV.list || {}).filter(l => l && l.length);
  if(!lists.length) return "";
  if(OV.visit && lists.some(l => l.includes(OV.visit))) return OV.visit;
  const l = lists[0];
  return l[l.length - 1] || "";
}

/* 판 머리글의 상태 칩 — 차수 배지 오른쪽. 빈 글이면 숨는다. */
function setChip(id, html){
  const n = el(id); if(!n) return;
  n.innerHTML = html || "";
  n.hidden = !html;
}

/* 보기 상태(크게 보기 · 직전 차수 대보기)를 머리글 칩으로 알린다.

   **사진 위에는 아무것도 얹지 않는다.** 예전에는 판 위에 배지를 띄웠는데 놓을
   자리가 없었다: 판은 십자 격자라 위 가운데가 곧 상악 칸이고, 네 모서리는 노트
   상자가 쓴다. 크게 보기에서도 캔버스가 판 자리를 통째로 채우므로 확대한 사진을
   가렸다. 머리글은 두 상태 모두에서 그대로 보이는 유일한 자리다.

   상태 자체는 판에 두른 노란 테두리(.board.peeking)가 계속 말해 주고, 칩은
   **무엇을 보는 중이고 어떻게 되돌리는지**만 맡는다.

   머리글은 IntraOral·TEMPLATE 두 탭이 함께 쓴다 — 판이 없는 탭에서는 거둔다. */
function drawPeekBadge(){
  if(!boardEl) return;
  boardEl.classList.toggle("peeking", PEEK.on && !ZOOM.on);
  const io = TAB === "io";
  const v = peekVisit();
  setChip("proc-zoom", ZOOM.on && io
    ? `크게 보기 · <kbd>Space</kbd> 로 판으로` : "");
  setChip("proc-peek", PEEK.on && io
    ? `${v ? esc(v) + " 차수" : "직전 차수"} 기준 · <kbd>Tab</kbd> 해제` : "");
}

/* 기준이 없을 때(초진) 아무 반응도 없으면 키가 안 먹은 건지 알 수 없다.
   대보기 이야기라 표시도 대보기 칩 자리에서 한다 — 눈이 한 곳만 보면 된다. */
function flashPeekNote(text){
  setChip("proc-peek", esc(text));
  clearTimeout(PEEK.timer);
  PEEK.timer = setTimeout(drawPeekBadge, 1800);
}

async function togglePeek(){
  if(!PEEK.on && !peekVisit()){
    flashPeekNote("직전 차수가 없습니다 — 대볼 기준이 없습니다");
    return;
  }
  PEEK.on = !PEEK.on;
  clearTimeout(PEEK.timer);
  drawPeekBadge();
  if(ZOOM.on){
    // 겹쳐보기를 켜지 않았어도 기준영상이 필요하다 — 그때 받아 둔다
    if(PEEK.on && !OV.img) await loadOverlayImg();
    renderEditor();
  }else{
    redrawBoardSlots();
  }
}

function redrawBoardSlots(){
  for(const k of Object.keys(slotCanvas)) renderSlot(k);
}

async function pick(key){
  const p = primaryOf(key); if(!p) return;
  const face = isFaceKey(key), extra = isExtraKey(key);
  const meta = (face || extra) ? null : SLOTS.find(x => x.key === key);
  ED.slot = key;
  // 추가 작업용의 구도는 사진이 아니라 세션의 extra_editors 에 산다 — 프레이밍 없이 원본에서 시작
  if(extra){ const z = (REVIEW && REVIEW.extra_editors || {})[p.id]; p.editor = z ? {...z} : {dx:0, dy:0, scale:1, angle:0}; p.editor0 = {dx:0, dy:0, scale:1, angle:0}; }
  ED.dx = p.editor.dx; ED.dy = p.editor.dy; ED.scale = p.editor.scale; ED.angle = p.editor.angle;
  ED.flip_v = !!p.flip_v;
  ED.bright = +p.brightness || 0;
  const img = await getImg(p.thumb);
  if(ED.slot !== key) return;             // 받는 사이 다른 자리로 옮겼다
  ED.img = img;
  // 범위를 **먼저** 잡는다 — 아래 syncKnobs 가 이 범위로 값을 자른다.
  const box = canvasSize(key);
  setMoveRange(["ed-tx", "v-tx", "ed-ty", "v-ty"], box.w, box.h);
  // 얼굴은 십자뷰 판에 자리가 없다 — 판의 강조는 모두 끄고 선택기만 표시한다.
  [...boardEl.children].forEach(c => c.setAttribute(
    "aria-pressed", String(!!meta && c.style.gridArea === meta.area)));
  [...segEl.children].forEach(g => g.setAttribute("aria-pressed", g.dataset.key === key));
  // 얼굴은 십자뷰 판에 자리가 없다 — **판 자리를 그대로 무대로 쓴다.** 캔버스를
  // 그리로 옮기는 길은 이미 있다(크게 보기). 3:4 세로 사진이 가운데 서고 남는
  // 좌우는 십자뷰 슬라이드와 같은 색으로 채운다.
  if((face || extra) && !ZOOM.on){ ZOOM.face = true; toggleZoom(); }
  else if(!face && !extra && ZOOM.on && ZOOM.face){ ZOOM.face = false; toggleZoom(); }
  for(const host of [el("ed-fit"), zoomHost()])
    if(host) host.style.background = (face || extra) ? LETTERBOX : "";
  showPhotoDock();   // 노트 서식을 보던 중이면 사진 편집기로 돌아온다
  syncShapeBtn(extra ? p.id : null);
  el("dock-title").firstChild.textContent = extra
    ? `추가 ${extraOf().indexOf(p.id) + 1} · ${p.label || "—"} · 원본 · 정합 없음`
    : `${meta ? `${meta.nm} · 슬롯 ${meta.hk} · ` : faceLabel(key) + " · "}${p.label || "—"} ` +
      `${Math.round((p.confidence || 0) * 100)}%`;
  syncKnobs(); renderEditor();
  await syncOverlayBar(); renderEditor();   // 기준영상이 늦게 오면 한 번 더 그린다
}

el("ov-on").onchange = async e => {
  OV.on = e.target.checked;
  if(OV.on && !OV.img) await loadOverlayImg();
  renderEditor();
  redrawBoardSlots();          // 십자뷰 다섯 슬롯도 같이 켜고 끈다
};
el("ov-visit").onchange = async e => {
  OV.visit = e.target.value; OV.img = null;
  OV.board = {};               // 다섯 칸 전부 새 차수로 다시 받는다
  if(OV.on) await loadOverlayImg();
  renderEditor();
  drawPeekBadge();                        // 대보기 중이면 배지의 차수도 바뀐다
  if(OV.on || PEEK.on) redrawBoardSlots();
};

/* 어느 슬롯에 어느 차수를 겹쳐볼 수 있나. 세션마다 한 번만 물어본다. */
async function loadRefList(){
  OV.list = {}; OV.img = null; OV.slot = null; OV.board = {};
  if(!SESSION) return;
  OV.list = await api(`/api/references/${SESSION.session_id}`).catch(() => ({})) || {};
}

/* ── 기준 겹쳐보기 (아나글리프) ───────────────────────────────────────────────
   기준영상과 지금 구도를 **채널을 갈라** 합친다: 기준은 빨강, 현재는 청록. 맞는
   곳은 회색으로 사라지고 **어긋난 곳만 색이 남는다.** 반투명으로 포개면 둘 다
   흐려질 뿐 어디가 틀렸는지는 안 보인다.

   밝기를 먼저 편다(히스토그램 평활화). 차수마다 노출이 달라서 그냥 겹치면 밝기
   차이가 통째로 색으로 남고, 정작 봐야 할 어긋남이 그 아래 묻힌다.

   합성은 화면에서 한다 — 서버로 보내면 드래그를 못 따라가고, 따라가지 못하는
   겹쳐보기는 맞추는 도구가 아니라 그림일 뿐이다. */
const OV = {on: false, visit: "", img: null, slot: null, list: {}, board: {}};

/* 회전·축소로 드러나는 빈 자리 색. 서버 설정에서 받아 화면도 같은 값을 쓴다 —
   검수 화면과 결과물이 달라 보이면 안 된다. 받기 전 잠깐은 검정이다. */
let LETTERBOX = "#000";

function equalize(d){                     // 8비트 그레이 히스토그램 평활화
  const n = d.length / 4, hist = new Uint32Array(256);
  const g = new Uint8ClampedArray(n);
  for(let i = 0; i < n; i++){
    // ImageData 는 RGBA 다 — cv2 의 BGR 가중치를 그대로 쓰면 R 과 B 가 뒤바뀐다
    const v = (d[i*4] * 0.299 + d[i*4+1] * 0.587 + d[i*4+2] * 0.114) | 0;
    g[i] = v; hist[v]++;
  }
  const lut = new Uint8ClampedArray(256);
  let acc = 0;
  for(let v = 0; v < 256; v++){ acc += hist[v]; lut[v] = acc * 255 / n; }
  for(let i = 0; i < n; i++) g[i] = lut[g[i]];
  return g;
}

function drawAnaglyph(ctx, W, H, refImg, curImg, st, flipV, bright){
  const a = document.createElement("canvas"), b = document.createElement("canvas");
  a.width = b.width = W; a.height = b.height = H;
  // 기준영상은 **이전 차수 슬라이드에 보이던 그림**이라 창에 그대로 깔면 된다
  drawComposite(a.getContext("2d"), W, H, refImg, {dx:0, dy:0, scale:1, angle:0}, false, false);
  drawComposite(b.getContext("2d"), W, H, curImg, st, false, flipV, bright);
  const A = a.getContext("2d").getImageData(0, 0, W, H);
  const B = b.getContext("2d").getImageData(0, 0, W, H);
  const ga = equalize(A.data), gb = equalize(B.data);
  const out = ctx.createImageData(W, H);
  for(let i = 0; i < ga.length; i++){
    out.data[i*4]   = ga[i];              // R = 기준
    out.data[i*4+1] = gb[i];              // G,B = 현재 (청록)
    out.data[i*4+2] = gb[i];
    out.data[i*4+3] = 255;
  }
  ctx.putImageData(out, 0, 0);
  ctx.strokeStyle = "rgba(61,144,240,.65)"; ctx.lineWidth = 2;
  ctx.strokeRect(1, 1, W - 2, H - 2);
}

async function syncOverlayBar(){
  const bar = el("ov-bar"); if(!bar) return;
  const list = OV.list[ED.slot] || [];
  bar.hidden = !(ED.slot && list.length);          // 초진에는 기준이 없다
  // 대보기 안내도 같이 — 기준이 없으면 Tab 이 할 일이 없다. Space·Shift 줄은
  // 초진에서도 쓰는 키라 안내 블록 자체는 늘 떠 있다.
  const peekHint = el("hint-peek");
  if(peekHint) peekHint.hidden = bar.hidden;
  if(bar.hidden){ OV.img = null; return; }
  const sel = el("ov-visit");
  // **직전 차수가 기본이다.** 목록은 차수 오름차순이라 마지막이 직전이다.
  // 사람이 같은 슬롯에서 고른 차수만 그보다 우선한다.
  const want = (list.includes(OV.visit) && OV.slot === ED.slot) ? OV.visit
             : list[list.length - 1];
  sel.innerHTML = list.map(v =>
    `<option value="${v}"${v === want ? " selected" : ""}>${v === REF_LABEL ? "기준 사진" : `${vn(v)} 차수`}</option>`).join("");
  if(OV.slot !== ED.slot || OV.visit !== want || !OV.img){
    OV.slot = ED.slot; OV.visit = want; OV.img = null;
    // 대보기(Tab)도 이 그림을 쓴다 — 자리를 옮겨도 대보기가 꺼지지 않게 함께 받는다
    if(OV.on || PEEK.on) await loadOverlayImg();
  }
}

async function loadOverlayImg(){
  if(!SESSION || !OV.slot || !OV.visit) return;
  try{
    OV.img = await getImg(
      `/api/reference/${SESSION.session_id}/${OV.slot}?visit=${OV.visit}`);
  }catch(e){ OV.img = null; }
}

function renderEditor(){
  const cv = el("ed-canvas"); if(!cv || !ED.slot) return;
  const {w, h} = fitCanvas(cv, ED.slot);
  const ctx = cv.getContext("2d");
  // 크게 보는 중의 Tab — **이 자리에서** 직전 차수로 깜빡인다. 기준영상은 이미
  // 창 좌표라 지금 조정값을 얹지 않는다: 얹으면 기준이 아니게 된다.
  if(ZOOM.on && PEEK.on && OV.img && OV.slot === ED.slot){
    drawComposite(ctx, w, h, OV.img, {dx:0, dy:0, scale:1, angle:0}, false, false);
  }else if(OV.on && OV.img && OV.slot === ED.slot){
    drawAnaglyph(ctx, w, h, OV.img, ED.img, ED, ED.flip_v, ED.bright);
  }else{
    drawComposite(ctx, w, h, ED.img, ED, true, ED.flip_v, ED.bright);
  }
  paintGrid(ctx, cv, w, h, slotWindow(ED.slot));
  updateReadout();
}

/* 확정 시 PPT에 들어갈 값 — 백엔드 editor_to_placement와 같은 산식 */
function updateReadout(){
  const win = slotWindow(ED.slot); if(!win || !HEALTH) return;
  const ppc = HEALTH.px_per_cm;
  const a = ED.img ? ED.img.width / ED.img.height : 4 / 3;
  const winA = win.w / win.h;
  const bw = a >= winA ? win.h * a : win.w;
  const bh = a >= winA ? win.h : win.w / a;
  const extW = bw * ED.scale, extH = bh * ED.scale;
  const cx = win.x + win.w / 2 + ED.dx / ppc, cy = win.y + win.h / 2 + ED.dy / ppc;
  el("readout").innerHTML =
    `PPT 기록값<br>rot <b>${Math.round(ED.angle * 60000)}</b> · ` +
    `크기 <b>${extW.toFixed(2)}×${extH.toFixed(2)}</b>cm<br>` +
    `오프셋 <b>(${(cx - extW / 2).toFixed(2)}, ${(cy - extH / 2).toFixed(2)})</b>cm`;
}

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

/* 값 칸에 숫자를 써 넣는다 — **지금 그 칸에 타이핑 중이면 건드리지 않는다.**
   드래그와 휠은 움직이는 내내 syncKnobs 를 부르는데, 그때마다 덮어쓰면 커서가
   튀고 `-` 나 `1` 만 친 중간 상태가 지워진다. */
function setNum(id, v){
  const n = el(id);
  if(n && n !== document.activeElement) n.value = v;
}

/* 값 칸 하나를 편집기에 잇는다.

   반영은 치는 도중(input)이 아니라 **다 치고 났을 때**(change) 한다 — `-` 만
   친 순간에 사진이 왼쪽 끝으로 튀면 안 된다. Enter 는 포커스를 놓아 같은 길로
   보낸다.

   `editable` 이 아니라고 하면(고를 자리가 없거나, 원본을 따라가는 파생 자리다)
   **저장으로 가지 않고 칸만 되돌린다** — 슬라이더 쪽 knob() 과 같은 규약이다.
   값이 범위 밖이거나 숫자가 아닐 때도 같은 길로 실제 값이 다시 써진다. */
function bindNum(id, lo, hi, step, get, set, apply, resync, editable){
  const n = el(id); if(!n) return;
  // 범위는 **칸에 적힌 것**을 쓴다 — 이동 폭은 창 크기에 따라 자리마다 다르고,
  // `setMoveRange` 가 min/max 를 갈아 끼운다. 여기서 굳혀 두면 바는 넓어졌는데
  // 값 칸과 ◀▶ 만 옛 범위에 갇힌다. 안 적혀 있으면 넘겨받은 값이다.
  const range = () => [n.min === "" ? lo : +n.min, n.max === "" ? hi : +n.max];
  n.onchange = () => {
    // syncKnobs 는 타이핑 중인 칸을 건드리지 않는다 — 포커스를 먼저 놓아 주어야
    // 잘라 낸 값·되돌린 값이 칸에 실제로 써진다.
    n.blur();
    if(!editable()){ resync(); return; }
    const v = parseFloat(n.value);
    if(!Number.isFinite(v)){ resync(); return; }
    set(clamp(v, ...range()));
    apply();
  };
  n.onkeydown = e => { if(e.key === "Enter"){ e.preventDefault(); n.blur(); } };
  // ◀ ▶ — 한 칸씩 민다. 눈금에 **다시 맞춰** 놓는 것이 요령이다: 0.1 을 더하기만
  // 하면 부동소수 찌꺼기가 쌓여 3.0000000000000004° 같은 값이 칸에 뜬다.
  const bump = dir => {
    if(!editable()) return;
    const v = Math.round((get() + dir * step) / step) * step;
    set(clamp(+v.toFixed(4), ...range()));
    apply();
  };
  holdRepeat(el(id + "-dn"), () => bump(-1));
  holdRepeat(el(id + "-up"), () => bump(+1));
}

/* 버튼을 누르고 있으면 이어서 눌린다.

   한 칸이 0.1°·1px 이라 한 번씩만 먹으면 조금 옮기는 데도 손이 여러 번 간다.
   `click` 이 아니라 `pointerdown` 에서 시작하는 이유가 그것이다 — click 은 길게
   눌러도 한 번뿐이다. 창 어디서 손을 떼든 멈추도록 문서에도 걸어 둔다. */
function holdRepeat(btn, fn){
  if(!btn) return;
  let wait = null, tick = null;
  const stop = () => { clearTimeout(wait); clearInterval(tick); wait = tick = null; };
  btn.addEventListener("pointerdown", e => {
    if(btn.disabled || e.button) return;
    e.preventDefault();          // 포커스를 주지 않는다 — Space 가 '크게 보기'와 겹친다
    fn();
    wait = setTimeout(() => { tick = setInterval(fn, 60); }, 400);
  });
  for(const ev of ["pointerup", "pointercancel", "pointerleave"])
    btn.addEventListener(ev, stop);
  addEventListener("pointerup", stop);
  addEventListener("pointercancel", stop);
}

/* 조절 바 한 칸에 값을 쓴다. 자르는 기준은 **그 바에 적힌 범위**다.

   여기에 숫자를 못 박으면 범위를 넓혀도 바는 옛 자리에 붙어 있고, 사람이 그 바를
   건드리는 순간 `oninput` 이 그 값을 읽어 사진을 거기로 끌어당긴다 — 넓힌 것이
   도로 무효가 된다. 드래그는 원래 제한이 없어서 그 어긋남은 지금도 난다. */
function knobVal(id, v){
  const n = el(id); if(!n) return;
  n.value = Math.round(clamp(v, +n.min, +n.max));
}

function syncKnobs(){
  el("ed-angle").value = ED.angle.toFixed(1);
  el("ed-scale").value = Math.round(clamp(ED.scale, .5, 2) * 100);
  knobVal("ed-tx", ED.dx);
  knobVal("ed-ty", ED.dy);
  el("ed-bright").value = Math.round(clamp(ED.bright, -50, 50));
  setNum("v-angle", ED.angle.toFixed(1));
  setNum("v-scale", Math.round(ED.scale * 100));
  setNum("v-tx", Math.round(ED.dx));
  setNum("v-ty", Math.round(ED.dy));
  setNum("v-bright", Math.round(ED.bright));
}

function afterEdit(){
  const p = primaryOf(ED.slot);
  if(p) p.editor = {dx: ED.dx, dy: ED.dy, scale: ED.scale, angle: ED.angle};
  syncKnobs(); renderEditor(); renderSlot(ED.slot); saveEdit();
}

/* 밝기는 **사진**에 붙는다 — 자리마다 다른 구도(/api/adjust)와 통로를 나눠 둔
   이유가 그것이다. 같은 사진이 여러 자리에 들어가면 밝기도 같이 따라간다. */
function afterBright(){
  const p = primaryOf(ED.slot);
  if(p) p.brightness = ED.bright;
  syncKnobs(); renderEditor(); renderSlot(ED.slot); saveBright();
}

/* 늦춰 보내는 저장. 보낼 내용은 **부른 순간에** 굳히고 열쇠(자리·사진)마다 따로 기다린다 —
   때가 됐을 때 "지금 고른 자리" 를 읽으면, 고치고 0.2초 안에 다른 자리로 옮겼을 때 앞자리
   편집이 서버에 가지 않는다. 화면에는 고친 구도가 보이는데 PPT 에는 옛 구도가 남는다.
   send 는 제 오류를 스스로 삼킨다. */
const SAVES = new Map();
function queueSave(key, ms, send){
  clearTimeout(SAVES.get(key)?.timer);
  const job = {};
  job.run = () => {
    clearTimeout(job.timer);
    return job.done ||= send().finally(() => { if(SAVES.get(key) === job) SAVES.delete(key); });
  };
  job.timer = setTimeout(job.run, ms);
  SAVES.set(key, job);
}
const flushSaves = () => Promise.all([...SAVES.values()].map(j => j.run()));
function dropSaves(){ for(const j of SAVES.values()) clearTimeout(j.timer); SAVES.clear(); }

/* 한 가지를 보내고 결과를 꼬리표에 적는다. 그 사이 다른 작업으로 넘어갔으면 null */
async function sendSave(url, body, mark, say = e => "저장 실패"){
  const sid = SESSION && SESSION.session_id;
  if(sid !== body.session_id) return null;
  try{
    const r = await api(url, {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify(body)});
    if(!SESSION || SESSION.session_id !== sid) return null;
    mark.textContent = "저장됨";
    return r;
  }catch(e){ mark.textContent = say(e); return null; }
}

function saveBrightOf(p, value, mark){
  if(!p || !SESSION) return;
  const body = {session_id: SESSION.session_id, photo_id: p.id, value};
  mark.textContent = "…";
  queueSave("bright:" + p.id, 200, () => sendSave("/api/brightness", body, mark));
}
const saveBright = () => saveBrightOf(primaryOf(ED.slot), ED.bright, el("ed-saved"));

function saveEdit(){
  const key = ED.slot; if(!key || !SESSION) return;
  // 얼굴·추가 작업용은 자리가 없으므로 사진으로 보낸다. 나머지는 같은 값이다.
  const face = isFaceKey(key), extra = isExtraKey(key), pid = key.slice((face ? FACE_KEY : EXTRA_KEY).length);
  const geo = {dx: ED.dx, dy: ED.dy, scale: ED.scale, angle: ED.angle};
  if(extra && REVIEW) (REVIEW.extra_editors = REVIEW.extra_editors || {})[pid] = geo;
  const body = {session_id: SESSION.session_id, ...(face || extra ? {photo_id: pid} : {slot: key}), ...geo};
  el("ed-saved").textContent = "…";
  queueSave("edit:" + key, 200, async () => {
    const r = await sendSave(face ? "/api/fl/adjust" : extra ? "/api/extra/adjust" : "/api/adjust", body, el("ed-saved"));
    if(!r) return;
    if(extra && r.editor && REVIEW && REVIEW.extra_editors[pid] === geo) REVIEW.extra_editors[pid] = r.editor;
    // 서버가 cover 조건으로 배율을 되돌릴 수 있다 — 창에 빈틈이 생기지 않게. 그 사이 더
    // 고쳤으면 다음 저장의 답이 맞춘다.
    const p = primaryOf(key);
    if(p && r.clamped_scale && Math.abs(r.clamped_scale - geo.scale) > 1e-6 && p.editor.scale === geo.scale){
      p.editor.scale = r.clamped_scale;
      if(ED.slot === key){ ED.scale = r.clamped_scale; syncKnobs(); renderEditor(); }
      renderSlot(key);
    }
  });
}

function bindEditor(){
  const cv = el("ed-canvas");
  el("ed-angle").oninput = () => { ED.angle = +el("ed-angle").value; afterEdit(); };
  el("ed-scale").oninput = () => { ED.scale = +el("ed-scale").value / 100; afterEdit(); };
  el("ed-tx").oninput = () => { ED.dx = +el("ed-tx").value; afterEdit(); };
  el("ed-ty").oninput = () => { ED.dy = +el("ed-ty").value; afterEdit(); };
  el("ed-bright").oninput = () => { ED.bright = +el("ed-bright").value; afterBright(); };
  // 값 칸과 ◀ ▶ 는 **조절 바와 같은 눈금**을 쓴다(회전 0.1° · 배율 1% · 이동 1px).
  // 배율만 칸의 단위가 % 라, 읽고 쓸 때 100 을 곱하고 나눈다.
  const onSlot = () => !!ED.slot;
  bindNum("v-angle", -180, 180, .1, () => ED.angle, v => ED.angle = v,
          afterEdit, syncKnobs, onSlot);
  bindNum("v-scale", 50, 200, 1, () => ED.scale * 100, v => ED.scale = v / 100,
          afterEdit, syncKnobs, onSlot);
  bindNum("v-tx", -9999, 9999, 1, () => ED.dx, v => ED.dx = v,
          afterEdit, syncKnobs, onSlot);
  bindNum("v-ty", -9999, 9999, 1, () => ED.dy, v => ED.dy = v,
          afterEdit, syncKnobs, onSlot);
  bindNum("v-bright", -50, 50, 1, () => ED.bright, v => ED.bright = v,
          afterBright, syncKnobs, onSlot);
  /* **initial-fit** = 자동으로 잡아 준 첫 구도. 재진이면 차수 간 정합 결과,
     초진이면 프레이밍 모델의 예측이고, 둘 다 못 쓴 자리에서만 cover-fit 이다.
     예전에는 무조건 cover-fit(가운데·무회전)으로 돌아가서, 손이 미끄러졌을 때
     되돌리면 **정합까지 함께 버려졌다** — 그 자리를 다시 잡으려면 눈대중으로
     맞추는 수밖에 없었다. 서버가 그 값을 editor0 로 함께 내려 준다. */
  /* raw = **아무 조정도 없는 상태**. 원본이 창을 덮도록만 놓는다(cover-fit).
     initial-fit 이 "자동이 잡아 준 자리" 라면 이쪽은 "손도 자동도 대기 전" 이다 —
     자동 결과가 엉뚱할 때 거기서 다시 시작할 자리가 필요하다.
     밝기는 건드리지 않는다: 구도와 통로가 다르고(사진에 붙는다) 옆 버튼도 그렇다. */
  el("ed-reset-raw").onclick = () => {
    if(!primaryOf(ED.slot)) return;
    ED.dx = 0; ED.dy = 0; ED.scale = 1; ED.angle = 0;
    afterEdit();
  };
  el("ed-reset").onclick = () => {
    const p = primaryOf(ED.slot); if(!p) return;
    const z = p.editor0 || {dx: 0, dy: 0, scale: 1, angle: 0};
    ED.dx = z.dx; ED.dy = z.dy; ED.scale = z.scale; ED.angle = z.angle;
    afterEdit();
  };
  const back = el("nt-back");
  if(back) back.onclick = () => { showPhotoDock(); if(ED.slot) pick(ED.slot); };
  cv.addEventListener("pointerdown", e => {
    if(!ED.slot) return;
    ED.drag = true; ED.lx = e.offsetX; ED.ly = e.offsetY; cv.setPointerCapture(e.pointerId);
  });
  cv.addEventListener("pointermove", e => {
    if(!ED.drag) return;
    const f = cv.width / cv.clientWidth;
    ED.dx += (e.offsetX - ED.lx) * f; ED.dy += (e.offsetY - ED.ly) * f;
    ED.lx = e.offsetX; ED.ly = e.offsetY;
    syncKnobs(); renderEditor();
  });
  cv.addEventListener("pointerup", () => { if(ED.drag){ ED.drag = false; afterEdit(); } });
  cv.addEventListener("wheel", e => {
    if(!ED.slot) return;
    e.preventDefault();
    ED.scale = clamp(ED.scale * (e.deltaY < 0 ? 1.03 : .97), .5, 2);
    afterEdit();
  }, {passive:false});
}

/* ══ 격자 보기 (Shift) ═══════════════════════════════════════════════════════
   구도를 **재는** 도구다. 기울었는가, 가운데인가, 직전 차수와 배율이 같은가 —
   눈대중으로는 안 되는 판단들이라 자를 대야 한다.

   격자는 **창에 고정**된다. 사진을 따라 돌면 기준이 함께 기울어 항상 맞아
   보이므로, 기울었는지를 영영 알 수 없다. 사진만 그 아래에서 움직인다.

   PPT 에는 들어가지 않는다 — 여기는 화면을 그리는 길이고, 슬라이드를 만드는
   길(`_compose_deck`)은 따로다. 막을 것이 없다. */
const GRID = {on: false};

/* 격자 간격(cm). **짧은 변이 8칸을 넘지 않는 가장 촘촘한 값**을 고른다.

   창이 자리마다 다르기 때문이다: 십자뷰 슬롯은 8.4×6.3, 얼굴 자리는 12.7×17.5.
   한 값으로 못박으면 한쪽은 방충망이 되고 다른 쪽은 성깁니다. 이 규칙이면
   십자뷰는 1cm(8×6칸), 얼굴은 2cm(6×8칸)가 되어 눈에 보이는 밀도가 맞고,
   창 크기가 다른 수제 덱에서도 같은 규칙으로 따라간다. */
function gridStep(win){
  const short = Math.min(win.w, win.h);
  for(const cm of [1, 2, 5]) if(short / cm <= 8) return cm;
  return 5;
}

/* 중심에서 바깥으로 그은 선들의 좌표.

   **가장자리가 아니라 중심에 문다.** 8.4cm 창의 절반은 4.2cm 라, 가장자리에서
   1cm 씩 세면 4.0 과 5.0 에 선이 가고 정작 가장 중요한 중심선이 격자에서
   빗나간다. 중심을 첫 선으로 두면 그 일이 없다(반환값 [0]번이 중심). */
function gridLines(center, size, step){
  const out = [];
  for(let v = center; v > 0; v -= step) out.push(v);
  for(let v = center + step; v < size; v += step) out.push(v);
  return out;
}

/* 캔버스 위에 격자를 얹는다. 켜져 있지 않거나 창을 모르면 아무것도 안 한다.

   굵기를 화면 기준으로 환산하는 것이 요령이다. 캔버스 고유 크기(840px)와 화면
   표시 크기(≈320px)가 다르므로, 캔버스 1px 선은 화면에서 0.4px 가 되어 사라진다.
   드래그 환산이 쓰는 그 배율을 그대로 쓰면 판·편집기·크게 보기 어디서든 화면에서
   같은 굵기로 보인다.

   선을 두 번 긋는 이유 — 구내 사진 한 장에 붉은 잇몸·흰 치아·검은 레터박스가
   함께 있어서 한 가지 색으로는 어딘가에서 반드시 묻힌다. 검은 선을 한 픽셀
   밀어 깔고 그 위에 흰 선을 올리면 어느 바탕에서도 남는다. */
function paintGrid(ctx, cv, W, H, win){
  if(!GRID.on || !win || !win.w || !win.h) return;
  const step = gridStep(win) * (W / win.w);
  if(!(step > 2)) return;                    // 너무 촘촘하면 그리지 않는다
  // 화면에서의 굵기로 환산한다 — 격자 1.5px, 중심 십자 2.5px.
  // 그림자 오프셋은 **그 선의 굵기와 같게** 둔다. 굵기와 따로 놀면 번진 것처럼
  // 보이고, 굵어질수록 그 어긋남이 눈에 띈다.
  // **화면에 안 붙어 있으면 그리지 않는다.** 숨은 칸은 clientWidth 가 0 이라
  // 배율을 알 수 없고, 그대로 그리면 선이 제 굵기의 1/4 로 얇게 박힌다.
  // 탭이 열릴 때 그 판을 다시 그리므로(showTab) 빠뜨리지 않는다.
  if(!cv.clientWidth) return;
  const px = cv.width / cv.clientWidth;
  const thin = px * 1.5, thick = px * 2.5;
  const cx = W / 2, cy = H / 2;
  const xs = gridLines(cx, W, step), ys = gridLines(cy, H, step);

  ctx.save();
  for(const [color, off] of [["rgba(0,0,0,.40)", thin], ["rgba(255,255,255,.32)", 0]]){
    ctx.strokeStyle = color; ctx.lineWidth = thin;
    ctx.beginPath();
    for(let i = 1; i < xs.length; i++){ ctx.moveTo(xs[i] + off, 0); ctx.lineTo(xs[i] + off, H); }
    for(let i = 1; i < ys.length; i++){ ctx.moveTo(0, ys[i] + off); ctx.lineTo(W, ys[i] + off); }
    ctx.stroke();
  }
  // 중심 십자 — 지금 무엇을 기준으로 보는지가 한눈에 잡혀야 한다
  for(const [color, off] of [["rgba(0,0,0,.35)", thick], ["rgba(61,144,240,.9)", 0]]){
    ctx.strokeStyle = color; ctx.lineWidth = thick;
    ctx.beginPath();
    ctx.moveTo(cx + off, 0); ctx.lineTo(cx + off, H);
    ctx.moveTo(0, cy + off); ctx.lineTo(W, cy + off);
    ctx.stroke();
  }
  ctx.restore();
}

/* 창 크기가 바뀌면 캔버스가 화면에서 차지하는 크기도 바뀐다. 격자 굵기는 그
   비율로 정해지므로 다시 그려야 굵기가 유지된다 — 사진은 CSS 가 늘려 주지만
   격자는 캔버스에 박힌 그림이라 저절로 따라오지 않는다. */
let gridResizeTimer = null;
addEventListener("resize", () => {
  if(!GRID.on || VIEW !== "proc") return;
  clearTimeout(gridResizeTimer);
  gridResizeTimer = setTimeout(() => {
    if(ED.slot) renderEditor();
    redrawBoardSlots();
  }, 150);
});

function toggleGrid(){
  GRID.on = !GRID.on;
  renderEditor();
  redrawBoardSlots();
  renderFaceEditor();
  // 얼굴 탭의 슬라이드 시트도 함께 — 안 그리면 Shift 를 눌러도 그 칸만 옛 그림이다
  for(const k of Object.keys(faceCanvas)) renderFaceCell(k);
}

/* Shift 톡 — **단독으로 눌렀다 뗐을 때만** 반응한다.

   사이에 다른 키나 마우스가 끼면 그건 Shift+Tab(슬라이더에 갇힌 포커스를 빼내는
   길, 일부러 브라우저에 넘겨준다)이거나 Shift+클릭이지 격자를 켜라는 뜻이 아니다.
   창이 포커스를 잃으면 추적을 접는다 — 떼는 신호를 못 받고 남은 상태로 다음
   Shift 가 엉뚱하게 반응하는 것을 막는다. */
let shiftAlone = false;
addEventListener("keydown", e => {
  if(e.key === "Shift"){ if(!e.repeat) shiftAlone = true; return; }
  shiftAlone = false;
}, true);
addEventListener("keyup", e => {
  if(e.key !== "Shift") return;
  const alone = shiftAlone; shiftAlone = false;
  if(!alone || VIEW !== "proc") return;
  const t = document.activeElement;   // 글 치는 중이면 격자가 튀어나오면 안 된다
  if(t && (t.isContentEditable || t.tagName === "TEXTAREA" ||
           (t.tagName === "INPUT" && t.type !== "range"))) return;
  toggleGrid();
}, true);
addEventListener("pointerdown", () => { shiftAlone = false; }, true);
addEventListener("blur", () => { shiftAlone = false; });

/* 키보드: 1~5 슬롯, 방향키 이동, Q/E 회전, A/D 배율, W/S 밝기 (e.code라 한/영 무관) */
addEventListener("keydown", e => {
  if(VIEW !== "proc") return;
  // 글을 치는 중에는 사진이 움직이면 안 된다. TEXTAREA(노트 오버레이)가 빠져
  // 있어서 Q/E·A/D·방향키가 사진 회전·배율·이동으로 새어 들어갔다.
  const t = e.target;
  if(t && (t.isContentEditable || t.tagName === "TEXTAREA" ||
           (t.tagName === "INPUT" && t.type !== "range"))) return;
  const code = e.code;
  // FACE 탭도 같은 조작을 쓴다 — 대상만 자리(FED)로 바뀐다
  const face = TAB === "face";
  // Tab — 십자뷰를 직전 차수로 대본다. 브라우저의 **포커스 이동을 가로채는** 것이라
  // 이 화면에서만, 글 치는 칸이 아닐 때만 (위에서 이미 걸러졌다). Shift+Tab 은
  // 넘겨준다 — 슬라이더에 포커스가 남았을 때 키보드만으로 빠져나갈 길은 있어야 한다.
  if(code === "Tab" && !face && !e.shiftKey){
    e.preventDefault(); togglePeek(); return;
  }
  // Space — 지금 조정 중인 사진을 판 자리에 크게. 가로채지 않으면 포커스가 남은
  // 버튼이 눌리거나 화면이 스크롤된다(브라우저 기본 동작).
  if(code === "Space" && !face){
    e.preventDefault();
    if(!e.repeat) toggleZoom();
    return;
  }
  if(!face && TAB === "extra" && (code.startsWith("Digit") || code.startsWith("Numpad"))){
    const pid = extraOf()[+code.slice(-1) - 1];
    if(pid){ pick(EXTRA_KEY + pid); e.preventDefault(); }
    return;
  }
  if(!face && (code.startsWith("Digit") || code.startsWith("Numpad"))){
    const s = SLOTS.find(x => x.hk === +code.slice(-1));
    if(s && primaryOf(s.key)){ pick(s.key); e.preventDefault(); }
    return;
  }
  const E = face ? FED : ED;
  if(face ? !(FED.cell && faceSlots()[FED.cell]) : !ED.slot) return;
  // 파생 자리(10·11)는 슬라이드 4 좌측을 그대로 따라간다. 조절 바는 잠가 뒀는데
  // (setFaceKnobsEnabled) 키는 안 잠겨 있었다 — 사진이 화면에서는 움직이는데
  // 서버는 400 으로 되받아("조정할 수 없는 자리입니다") 저장 칸에 오류만 뜨고,
  // 새로고침하면 되돌아갔다. 두 조작이 같은 규칙을 써야 화면이 거짓말을 안 한다.
  if(face && (cellOf(FED.cell) || {}).from) return;
  // 한 번 누를 때 움직이는 양 = **조절 바 한 칸**. 이동 1px(0.1mm) · 회전 0.1°
  // · 배율 1%. 키와 슬라이더가 다른 눈금을 쓰면 "슬라이더로 1 올렸다가 키로
  // 되돌리기"가 안 되고, 같은 화면의 두 도구가 서로 다른 자를 들게 된다.
  // 크게 옮길 일은 드래그와 휠이 맡는다(눌러 두면 키가 자동 반복된다).
  const mv = 1, rot = .1, sc = .01, br = 1;
  const R = id => { const n = el((face ? "f" : "") + id); return n ? [+n.min, +n.max] : [-1e9, 1e9]; };
  // 밝기는 사진에 붙는 값이라 저장 통로가 구도와 다르다(/api/brightness). 어느
  // 쪽을 눌렀는지 갈라 둬야 뒤에서 맞는 곳으로 보낸다.
  let hit = true, bright = false;
  switch(code){
    // 범위는 슬라이더가 정한다 — 키와 슬라이더가 다른 자를 들면 안 된다
    case "ArrowLeft":  E.dx = clamp(E.dx - mv, ...R("ed-tx")); break;
    case "ArrowRight": E.dx = clamp(E.dx + mv, ...R("ed-tx")); break;
    case "ArrowUp":    E.dy = clamp(E.dy - mv, ...R("ed-ty")); break;
    case "ArrowDown":  E.dy = clamp(E.dy + mv, ...R("ed-ty")); break;
    case "KeyQ": E.angle = clamp(E.angle - rot, ...R("ed-angle")); break;
    case "KeyE": E.angle = clamp(E.angle + rot, ...R("ed-angle")); break;
    case "KeyA": E.scale = clamp(E.scale - sc, .5, 2); break;
    case "KeyD": E.scale = clamp(E.scale + sc, .5, 2); break;
    // 밝기 — A/D(배율) · Q/E(회전)와 같은 손자리에 위아래로 놓았다. 위가 밝게다.
    case "KeyW": E.bright = clamp(E.bright + br, -50, 50); bright = true; break;
    case "KeyS": E.bright = clamp(E.bright - br, -50, 50); bright = true; break;
    default: hit = false;
  }
  if(hit){
    e.preventDefault();
    if(bright) face ? afterFaceBright() : afterBright();
    else face ? afterFaceEdit() : afterEdit();
  }
});

/* ══ Pre-processing (AI) ═/* ══ Pre-processing (AI) ═════════════════════════════════════════════════════
   상자 = 순서 있는 목록. 맨 위가 슬라이드에 들어갈 대표, 아래는 같은 자리의
   추가 촬영본. 사진을 끌어 상자를 옮기고, ▲로 대표를 바꾼다. */
const BINS = [
  {key:"FACE",       label:"FACE"},
  {key:"SLOT_FRONT", label:"IO_FRONT"},
  {key:"SLOT_LEFT",  label:"IO_RIGHT"},
  {key:"SLOT_RIGHT", label:"IO_LEFT"},
  {key:"SLOT_UPPER", label:"IO_UPPER"},
  {key:"SLOT_LOWER", label:"IO_LOWER"},
];

async function runClassify(){
  showView("pre");
  preMsg("분류 중…", "busy");
  loadRefList();          // 겹쳐보기 목록 (재진에서만 내용이 있다)
  const sid = SESSION.session_id;
  try{
    if(!applyState(sid, await api(`${FAST ? "/api/fl" : "/api"}/classify/${sid}`, {method:"POST"}))) return;
    preMsg("");
    drawBins();
    renderVisitBadges();   // 예상 기준 → 실제로 정합에 쓰인 기준으로 갱신
    if(!FAST) drawFace();
  }catch(e){ preMsg(e.message, "err"); }
}
function preMsg(text, kind){
  const n = el("pre-msg"); if(!n) return;
  n.textContent = text || ""; n.dataset.kind = kind || "";
}

const othersOf = () => STAGED.filter(p => !p.slot && !extraOf().includes(p.id));
const extraOf = () => (REVIEW && REVIEW.extra) || [];
const REF_LABEL = "기준";

/* 추가 작업용의 창 비율 버튼 — 지금 모양의 **반대**를 글자로 보인다(누르면 그리 바뀐다).
   얼굴 라벨이면 세로가 기본. 바꾸면 서버가 조정값을 초기화하므로 다시 pick 해 그린다. */
function syncShapeBtn(pid){
  const row = el("ed-shape-row"), b = el("ed-shape"); if(!row || !b) return;
  row.hidden = !pid;
  if(!pid) return;
  const shape = (REVIEW && REVIEW.extra_shapes || {})[pid] || "landscape";
  b.textContent = shape === "portrait" ? "가로(4:3) 창으로" : "세로(3:4) 창으로";
  b.dataset.next = shape === "portrait" ? "landscape" : "portrait";
  b.onclick = async () => {
    try{
      const r = await api("/api/extra/shape", {method:"POST", headers:{"Content-Type":"application/json"},
        body: JSON.stringify({session_id: SESSION.session_id, photo_id: pid, shape: b.dataset.next})});
      if(REVIEW){ for(const k of ["extra", "extra_editors", "extra_window", "extra_windows", "extra_shapes"]) if(k in r) REVIEW[k] = r[k]; }
      pick(EXTRA_KEY + pid);                 // 새 창 크기로 캔버스를 다시 세운다
    }catch(e){ uiAlert(e.message || "비율을 바꾸지 못했습니다"); }
  };
}   // Fastest Lap 이 기준 사진에 정합했을 때 ref_visit 에 넣는 글자 (fastlap.py REF_KEY)
const photoOf = pid => STAGED.find(p => p.id === pid);
/* 구내 자리 이름 — 우리말과 코드를 같이. 검수 화면의 1~5 번호와 이어진다. */
const SLOT_NM = {SLOT_FRONT: ["정면", 1], SLOT_LEFT: ["우측", 2], SLOT_RIGHT: ["좌측", 3],
                 SLOT_UPPER: ["상악", 4], SLOT_LOWER: ["하악", 5]};

function photoCard(p, isPrimary, binKey){   // binKey는 PPT 배지 표시에만 쓰인다
  const low = p.confidence < 0.75;
  return `<figure class="ph-card${isPrimary ? " primary" : ""}${low && isPrimary ? " chk" : ""}" draggable="true" data-pid="${p.id}" title="더블클릭하면 크게 봅니다">` +
    `<div class="pcimg">` +
      `<img src="${p.card || p.thumb}" alt="" draggable="false"${p.flip_v ? ` class="fv"` : ""} loading="lazy">` +
      (isPrimary && binKey && binKey !== "FACE" && binKey !== "EXTRA" ? `<span class="tagp">PPT</span>` : "") +
      `<button type="button" class="flipbar${p.flip_v ? " on" : ""}" data-flip="${p.id}" draggable="false" title="이 사진을 위아래로 뒤집습니다">↕ 상하반전${p.flip_v ? " 켜짐" : ""}</button>` +
    `</div>` +
    `<figcaption${low ? ` class="low"` : ""}>${p.label || "—"} ${Math.round((p.confidence || 0) * 100)}%</figcaption>` +
    `</figure>`;
}

/* 상하반전 — 교합면은 거울로 찍어 뒤집어 본다. 분류가 정한 기본값을 사진마다 고칠 수 있다. */
async function flipPhoto(pid, on){
  const sid = SESSION.session_id;
  try{
    // Fastest Lap 은 제 길로 — 기준 사진의 정합 캐시까지 같이 무효화한다
    const r = await api(FAST ? "/api/fl/flip" : "/api/flip", {method:"POST", headers:{"Content-Type":"application/json"},
      body: JSON.stringify(FAST ? {session_id: sid, photo_id: pid, on}
                                : {session_id: sid, photo_id: pid, flip_v: on})});
    if(!applyState(sid, r)) return;
    drawBins();
  }catch(e){ preMsg(e.status === 404 ? "상하반전은 서버 업데이트 뒤에 쓸 수 있습니다" : e.message, "err"); }
}

/* 얼굴 트레이 — 초진이면 케이스 양식의 자리(정면뷰 좌·우 …)를 점선으로 미리 그린다.
   자리마다 놓인 사진이 있으면 그 사진을, 없으면 이름만. 자리에 안 든 얼굴은 그 아래. */
function faceTrayHtml(list){
  const cells = faceTabOpen() ? faceCells().filter(c => !isManual(c.cell)) : [];
  const slots = (REVIEW && REVIEW.face_slots) || {};
  const placed = new Set(Object.values(slots));
  const head = `<div class="bin-h">얼굴 <span class="code">FACE</span><span class="hr">` +
    (cells.length ? `<span class="cnt">${cells.filter(c => slots[c.cell]).length} / ${cells.length}</span>` : "") +
    `<button type="button" class="minibtn" id="face-sort" title="EXIF 촬영 시각 순서로 세웁니다">촬영순</button>` +
    `<span class="cnt">${list.length || ""}</span></span></div>`;
  if(!cells.length){
    return head + `<div class="bin-body grid3">` +
      (list.length ? list.map(p => photoCard(p, false, "FACE")).join("")
        : `<p class="bin-empty">${SESSION && SESSION.mode === "first" ? "얼굴 사진을 여기에" : "얼굴 사진 없음 · 재진에는 슬라이드에 넣지 않고 파일로만 저장합니다"}</p>`) +
      `</div>`;
  }
  const rest = list.filter(p => !placed.has(p.id));
  return head + `<div class="fslots">` + cells.map(c => {
    const pid = slots[c.cell], p = pid && photoOf(pid);
    return `<div class="fslot${p ? " has" : ""}" data-cell="${c.cell}" title="${slideName(c)} · ${posName(c.pos)}">` +
      (p ? `<img src="${p.card || p.thumb}" alt="" draggable="false">` : "") +
      `<span>${esc(slideName(c))}</span><small>${esc(posName(c.pos))}</small></div>`;
  }).join("") + `</div>` +
  (rest.length ? `<div class="bin-body grid3 rest">${rest.map(p => photoCard(p, false, "FACE")).join("")}</div>` : "");
}

function drawBins(){
  if(!REVIEW) return;
  // Fastest Lap 은 제 판(fast.js)을 그린다 — 얼굴 · 추가 작업용 · 분류 안 됨 상자도 거기서 채운다
  if(FAST) return fastDrawPairs();
  // fast 화면은 이 두 칸의 클래스를 제 것으로 갈아끼운다 — 본편으로 돌아오면
  // 되돌려 놓아야 격자가 그쪽 모양으로 남지 않는다.
  el("bins").className = "bins slots";
  el("bin-others").className = "bin wide others";
  el("bin-others").removeAttribute("data-pool");
  { const t = el("trays"), bf = el("bin-face"); if(t) t.className = "trays"; if(bf) bf.hidden = false; }
  const box = el("bins");
  box.innerHTML = BINS.filter(b => b.key !== "FACE").map(b => {
    const list = (REVIEW.bins && REVIEW.bins[b.key]) || [];
    const [nm, hk] = SLOT_NM[b.key] || [b.label, ""];
    const top = list[0];
    const conf = top ? Math.round((top.confidence || 0) * 100) : 0;
    return `<div class="bin slot${top && top.confidence < .75 ? " chk" : ""}" data-slot="${b.key}">` +
      `<div class="bin-h"><b>${nm}<span class="code">${b.label}</span></b><span class="hr">` +
        `<span class="hk">${hk}</span></span></div>` +
      `<div class="bin-body col">` +
        (list.length ? list.map((p, i) => photoCard(p, i === 0, b.key)).join("") +
                       (list.length === 1 ? `<p class="bin-empty emp"></p>` : "")
                     : `<p class="bin-empty">비어 있음</p>`) +
      `</div>` +
      `<div class="sf">` + (top ? `<span class="c${top.confidence < .75 ? " low" : ""}">${conf}%${top.confidence < .75 ? " · 확인" : ""}</span>` : `<span class="c low">빈 자리</span>`) +
        `<span>${list.length ? list.length + "장" : ""}</span></div>` +
    `</div>`;
  }).join("");
  const bindFlips = () => {
    for(const b of document.querySelectorAll("#bins [data-flip], #trays [data-flip]"))
      b.onclick = e => { e.stopPropagation(); const p = photoOf(b.dataset.flip); if(p) flipPhoto(p.id, !p.flip_v); };
  };

  const faces = (REVIEW.bins && REVIEW.bins.FACE) || [];
  el("bin-face").innerHTML = faceTrayHtml(faces);
  const sortBtn = el("face-sort");
  if(sortBtn) sortBtn.onclick = sortFace;

  const extra = extraOf().map(photoOf).filter(Boolean);
  el("bin-extra").innerHTML =
    `<div class="bin-h">추가 작업용 <span class="code">EXTRA</span><span class="hr"><span class="cnt">${extra.length || ""}</span></span></div>` +
    `<div class="bin-body row">` +
      (extra.length ? extra.map(p => photoCard(p, false, "EXTRA")).join("")
                    : `<p class="bin-empty">슬라이드에는 넣지 않고 조정해서 파일로만 저장할 사진<br>(예: 구내 부분 사진)</p>`) +
    `</div>`;

  const others = othersOf();
  el("bin-others").innerHTML =
    `<div class="bin-h">분류 안 됨 <span class="code">OTHERS</span><span class="hr"><span class="cnt">${others.length || ""}</span></span></div>` +
    `<div class="bin-body row">` +
      (others.length ? others.map(p => photoCard(p, false, null)).join("")
                     : `<p class="bin-empty">없음 · 여기 놓인 사진은 저장되지 않습니다</p>`) +
    `</div>`;
  bindFlips();

  const missing = BINS.filter(b => b.key !== "FACE" && !((REVIEW.bins[b.key] || []).length));
  el("pre-n").textContent = `${STAGED.length}장` + (missing.length ? ` · 빈 자리 ${missing.length}` : "");
  el("btn-toproc").disabled = missing.length > 0;
  bindBinDnD();
  bindLightbox();
  syncTabs();
}

/* ── 크게 보기 ────────────────────────────────────────────────────────────────
   사진 카드를 더블클릭하면 화면 전체로 본다. ← → 로 담은 사진을 차례로 넘기고,
   + − 와 휠로 확대, 드래그로 이동, F 로 상하반전, Esc 로 닫는다. */
const LBX = {list: [], i: 0, zoom: 1, dx: 0, dy: 0};
function lbxPhotoList(){
  // 자동 분류 화면의 순서대로 — 구내 다섯 자리 → 얼굴 → 추가 작업용 → 분류 안 됨
  const seen = new Set(), out = [];
  const push = p => { if(p && !seen.has(p.id)){ seen.add(p.id); out.push(p); } };
  for(const b of BINS.filter(x => x.key !== "FACE")) for(const p of ((REVIEW && REVIEW.bins && REVIEW.bins[b.key]) || [])) push(p);
  for(const p of ((REVIEW && REVIEW.bins && REVIEW.bins.FACE) || [])) push(p);
  for(const pid of extraOf()) push(photoOf(pid));
  for(const p of STAGED) push(p);
  return out;
}
function lbxWhere(p){
  for(const b of BINS){
    const list = (REVIEW && REVIEW.bins && REVIEW.bins[b.key]) || [];
    const i = list.findIndex(x => x.id === p.id);
    if(i >= 0) return `${(SLOT_NM[b.key] || [b.label])[0]} · ${b.label}${i > 0 ? ` · 추가 촬영본 ${i}` : ""}`;
  }
  if(extraOf().includes(p.id)) return "추가 작업용";
  return "분류 안 됨";
}
function lbxRender(){
  const p = LBX.list[LBX.i]; if(!p) return;
  const img = el("lbx-img");
  img.src = p.thumb;                       // w 없이 = 원본 크기
  img.style.transform = `translate(${LBX.dx}px, ${LBX.dy}px) scale(${LBX.zoom})${p.flip_v ? " scaleY(-1)" : ""}`;
  el("lbx-zoom").textContent = Math.round(LBX.zoom * 100) + "%";
  el("lbx-cap").innerHTML = `<b>${esc(lbxWhere(p))}</b> · <code>${esc(p.name || p.file || "")}</code>` +
    ` · ${esc(p.label || "—")} ${Math.round((p.confidence || 0) * 100)}% · ${LBX.i + 1} / ${LBX.list.length}`;
  const fb = el("lbx-flip"); fb.classList.toggle("on", !!p.flip_v);
}
function openLightbox(pid){
  LBX.list = lbxPhotoList();
  LBX.i = Math.max(0, LBX.list.findIndex(p => p.id === pid));
  LBX.zoom = 1; LBX.dx = 0; LBX.dy = 0;
  el("lbx").hidden = false;
  lbxRender();
}
function closeLightbox(){ el("lbx").hidden = true; }
function lbxStep(d){
  if(!LBX.list.length) return;
  LBX.i = (LBX.i + d + LBX.list.length) % LBX.list.length;
  LBX.zoom = 1; LBX.dx = 0; LBX.dy = 0; lbxRender();
}
function lbxZoom(f){ LBX.zoom = Math.min(8, Math.max(.25, LBX.zoom * f)); lbxRender(); }
function bindLightbox(){
  for(const f of document.querySelectorAll(".ph-card, .fslot.has"))
    f.ondblclick = e => { e.preventDefault(); openLightbox(f.dataset.pid || ((REVIEW.face_slots || {})[f.dataset.cell])); };
}
{
  const L = el("lbx");
  if(L){
    el("lbx-close").onclick = closeLightbox;
    el("lbx-prev").onclick = () => lbxStep(-1);
    el("lbx-next").onclick = () => lbxStep(1);
    el("lbx-in").onclick = () => lbxZoom(1.25);
    el("lbx-out").onclick = () => lbxZoom(.8);
    el("lbx-fit").onclick = () => { LBX.zoom = 1; LBX.dx = 0; LBX.dy = 0; lbxRender(); };
    el("lbx-flip").onclick = () => { const p = LBX.list[LBX.i]; if(p) flipPhoto(p.id, !p.flip_v).then(() => { LBX.list = lbxPhotoList(); lbxRender(); }); };
    L.onclick = e => { if(e.target === L || e.target.id === "lbx-stage") closeLightbox(); };
    L.addEventListener("wheel", e => { e.preventDefault(); lbxZoom(e.deltaY < 0 ? 1.15 : 1 / 1.15); }, {passive: false});
    let drag = null;
    el("lbx-img").onpointerdown = e => { drag = {x: e.clientX - LBX.dx, y: e.clientY - LBX.dy}; e.target.setPointerCapture(e.pointerId); };
    el("lbx-img").onpointermove = e => { if(drag){ LBX.dx = e.clientX - drag.x; LBX.dy = e.clientY - drag.y; lbxRender(); } };
    el("lbx-img").onpointerup = () => { drag = null; };
    addEventListener("keydown", e => {
      if(L.hidden) return;
      if(e.key === "Escape"){ closeLightbox(); e.preventDefault(); }
      else if(e.key === "ArrowLeft") lbxStep(-1);
      else if(e.key === "ArrowRight") lbxStep(1);
      else if(e.key === "+" || e.key === "=") lbxZoom(1.25);
      else if(e.key === "-") lbxZoom(.8);
      else if(e.key === "0"){ LBX.zoom = 1; LBX.dx = 0; LBX.dy = 0; lbxRender(); }
      else if(e.key === "f" || e.key === "F") el("lbx-flip").click();
      else return;
      e.stopPropagation();
    }, true);
  }
}

/* 떨어뜨린 위치가 순서를 정한다 — 위쪽에 놓으면 대표가 된다.
   세로 상자는 Y, 가로 트레이(OTHERS)는 X 기준. */
function dropIndex(bin, e){
  const cards = [...bin.querySelectorAll(".ph-card")];
  const body = bin.querySelector(".bin-body");
  const row = !!body && body.classList.contains("row");
  const grid = !!body && body.classList.contains("grid3");
  for(let i = 0; i < cards.length; i++){
    const r = cards[i].getBoundingClientRect();
    if(grid){
      // 3열 격자는 읽기 순서(왼→오, 위→아래)로 센다. 윗줄이면 그 앞이고,
      // 같은 줄이면 카드의 좌우 중앙으로 앞뒤를 가른다.
      if(e.clientY < r.top) return i;
      if(e.clientY <= r.bottom && e.clientX < r.left + r.width / 2) return i;
      continue;
    }
    const mid = row ? r.left + r.width / 2 : r.top + r.height / 2;
    if((row ? e.clientX : e.clientY) < mid) return i;
  }
  return cards.length;
}

function bindBinDnD(){
  for(const f of document.querySelectorAll(".ph-card"))
    f.ondragstart = e => e.dataTransfer.setData("pid", f.dataset.pid);
  for(const bin of document.querySelectorAll(".bin")){
    bin.ondragover = e => { e.preventDefault(); bin.classList.add("over"); };
    bin.ondragleave = () => bin.classList.remove("over");
    bin.ondrop = e => {
      e.preventDefault(); bin.classList.remove("over");
      const pid = e.dataTransfer.getData("pid");
      if(!pid) return;
      // 얼굴 자리에 바로 놓으면 그 자리로 — FACE 상자에 넣은 뒤 자리를 배정한다
      const cell = e.target.closest && e.target.closest(".fslot");
      if(cell && bin.dataset.slot === "FACE"){
        assign(pid, "FACE", null).then(() => assignFace(cell.dataset.cell, pid)).then(() => drawBins());
        return;
      }
      assign(pid, bin.dataset.slot || null, dropIndex(bin, e));
    };
  }
}

/* FACE 상자를 촬영 순서로 세운다. 서버가 EXIF(서브초까지)·일련번호·파일명
   순으로 물러나며 정렬하므로, 여기서는 결과만 받아 다시 그린다. */
async function sortFace(){
  const btn = el("face-sort");
  if(btn) btn.disabled = true;
  const sid = SESSION.session_id;
  try{
    const r = await api(FAST ? "/api/fl/sort" : "/api/sort", {method:"POST",
      headers:{"Content-Type":"application/json"},
      body: JSON.stringify({session_id: sid, slot: "FACE"})});
    if(!applyState(sid, r)) return;
    drawBins();
    // 촬영시각이 없는 사진이 섞여 있으면 무엇을 근거로 세웠는지 알려준다 —
    // 조용히 파일명 순으로 세우면 사용자가 결과를 믿을 수 없다.
    preMsg(r.with_time === r.n ? `촬영순 정렬 · ${r.n}장`
      : `촬영순 정렬 · ${r.n}장 (EXIF 시각 ${r.with_time}장, 나머지는 파일명 순)`,
      r.with_time === r.n ? "ok" : "warn");
  }catch(e){ preMsg(e.message, "err"); }
  finally{ const b = el("face-sort"); if(b) b.disabled = false; }
}

async function assign(pid, slot, at){
  const sid = SESSION.session_id;
  try{
    const r = await api(FAST ? "/api/fl/assign" : "/api/assign", {method:"POST",
      headers:{"Content-Type":"application/json"},
      body: JSON.stringify({session_id: sid, photo_id: pid, slot, at})});
    if(!applyState(sid, r)) return;
    drawBins();
  }catch(e){ preMsg(e.message, "err"); }
}

/* ══ Setup ═══════════════════════════════════════════════════════════════════
   초진/재진을 사용자가 고르지 않는다. 폴더를 열면 서버가 PPT 유무로 판정한다. */
/* ── 서버 오류 기록 ────────────────────────────────────────────────────────
   서버가 처리하지 못한 예외는 종전에 서버 창(터미널)에만 찍혔다. 외래에서 쓰는
   사람은 그 창을 볼 수 없으니, 화면에는 정체불명의 말만 남고 원인은 아무도 모르는
   채 끝났다. 이제 기록을 여기 담아 두고 꼬리표 → 창으로 보여 준다. 스크린샷 한
   장이면 어디서 터졌는지가 넘어온다.

   함수 선언으로 둔다 — `api` 가 이 줄보다 위에서도 부를 수 있다. */
let LAST_ERR = null;

function noteServerError(url, detail, log){
  LAST_ERR = {url: String(url), detail: detail || "", log: log || "",
              at: new Date().toLocaleString("ko-KR")};
  const chip = el("err-chip");
  if(chip) chip.hidden = false;
}

function openErrLog(){
  if(!LAST_ERR) return;
  el("err-where").textContent = `${LAST_ERR.at} · ${LAST_ERR.url}`;
  el("err-log").textContent =
    (LAST_ERR.detail ? LAST_ERR.detail + "\n\n" : "") + LAST_ERR.log;
  el("dlg-err").showModal();
}

el("err-chip").onclick = openErrLog;
el("err-close").onclick = () => el("dlg-err").close();
el("err-copy").onclick = async e => {
  const b = e.currentTarget, label = b.textContent;
  try{
    await navigator.clipboard.writeText(el("err-log").textContent);
    b.textContent = "복사됨";
  }catch(_){
    // 클립보드가 막힌 환경 — 직접 긁어 갈 수 있게 통째로 선택해 준다
    const r = document.createRange(); r.selectNodeContents(el("err-log"));
    const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r);
    b.textContent = "선택됨 — Ctrl+C";
  }
  setTimeout(() => { b.textContent = label; }, 1600);
};

/* 서버가 준 사진·검수 상태를 받아들인다 — **물어본 작업이 아직 이 화면의 작업일 때만**.
   환자를 넘긴 뒤 늦게 온 앞 환자의 답이 뒤 환자의 상자를 덮으면 안 된다. */
function applyState(sid, r){
  if(!SESSION || SESSION.session_id !== sid) return false;
  STAGED = r.photos;
  if(r.review) REVIEW = r.review;
  return true;
}

const api = async (url, opt) => {
  const mine = SESSION;            // 이 요청을 보낸 작업
  const r = await fetch(url, opt);
  /* 본문을 **글자로 먼저** 받는다. 서버가 처리하지 못한 예외를 만나면 평문으로
     "Internal Server Error" 가 오는데, 그걸 곧장 JSON 으로 읽으면 화면에는 진짜
     원인 대신 `Unexpected token 'I', "Internal S"...` 가 뜬다. 사진을 올리다 그
     말을 본 사람이 있었다 — 서버에서 난 모든 오류가 그렇게 정체불명이 됐다.
     이제 파싱에 실패하면 받은 본문을 그대로 보여주고, 어디를 봐야 하는지 짚는다. */
  const body = r.status === 204 ? "" : await r.text();
  let d = null, isJson = false;
  if(body){
    try{ d = JSON.parse(body); isJson = true; }catch(_){ d = null; }
  }
  if(!r.ok){
    const plain = body.trim().replace(/\s+/g, " ").slice(0, 300);
    // 서버가 처리하지 못한 예외는 `trace` 를 함께 보낸다. 화면의 오류 문구는
    // 한 줄로 두고 — 무엇을 해야 하는지가 트레이스백에 묻히면 안 된다 — 기록은
    // 꼬리표로 넘겨 '자세히 보기' 창에서 보게 한다.
    const e = new Error(isJson
      ? (d?.detail || "요청 실패")
      : `서버 오류 (${r.status})${plain ? " — " + plain : ""}`);
    if(isJson && d?.trace) noteServerError(url, d.detail || "", d.trace);
    else if(!isJson && r.status >= 500) noteServerError(url, e.message, body);
    e.status = r.status; e.data = d;
    // 410 은 **보낼 때의 작업이 아직 이 화면의 작업일 때만** 만료로 본다 — 방금 버린
    // 이전 작업의 늦은 응답이 새로 시작한 작업을 지우면 안 된다.
    if(r.status === 410 && mine && mine === SESSION) onSessionExpired();
    throw e;
  }
  // 200 인데 JSON 이 아니다. null 을 조용히 돌려주면 부르는 쪽에서 엉뚱한 자리의
  // TypeError 로 터진다 — 여기서 무슨 일인지 말하고 멈춘다.
  if(body && !isJson){
    const e = new Error(`서버 응답을 읽지 못했습니다 (${r.status})`);
    e.status = r.status; e.data = null;
    throw e;
  }
  return d;
};

/* 서버는 확정되지 않은 세션을 48시간 뒤 임시 업로드째로 걷어간다(410 Gone).
   그 뒤로는 무슨 요청을 해도 실패하므로, 화면마다 제각각인 오류 메시지로
   흘려보내지 않고 Setup으로 되돌려 무슨 일이 있었는지 분명히 알린다. */
function onSessionExpired(){
  if(!SESSION) return;              // 이미 정리됨 — 알림을 두 번 띄우지 않는다
  resetSession();
  showView("setup");
  banner("warn", `<b>장시간 사용하지 않아 세션이 종료되었습니다</b>
     <span class="grow">올렸던 사진은 저장되지 않았습니다. 환자를 다시 골라 시작해 주세요.</span>
     <button class="btn" onclick="this.closest('.banner').hidden=true">닫기</button>`);
}

/* ── 앱 안 확인 창 ──────────────────────────────────────────────────────────
   브라우저의 confirm/alert/prompt 는 테마도 스타일도 없고, 크롬은 몇 번 반복되면
   "이 페이지의 추가 대화상자 차단" 을 띄워 그 뒤의 확인을 전부 자동 취소한다 —
   되돌릴 수 없는 결정을 묻는 자리에 쓸 수 없다. 하나의 <dialog> 로 셋을 대신한다.
   함수 선언 — 위쪽 핸들러가 먼저 참조한다. */
function uiAsk(kind, msg, opt){
  opt = opt || {};
  const d = el("dlg-ask"); if(!d) return Promise.resolve(kind === "confirm" ? confirm(msg) : kind === "prompt" ? prompt(msg, opt.value) : (alert(msg), undefined));
  const lines = String(msg).split("\n");
  el("ask-title").textContent = opt.title || lines[0];
  el("ask-body").innerHTML = lines.slice(opt.title ? 0 : 1).filter(Boolean).map(l => `<p>${esc(l)}</p>`).join("");
  const inp = el("ask-input"); inp.hidden = kind !== "prompt"; inp.value = opt.value || "";
  const ok = el("ask-ok"), cancel = el("ask-cancel");
  ok.textContent = opt.ok || (kind === "alert" ? "확인" : "계속");
  ok.classList.toggle("danger", !!opt.danger);
  ok.classList.toggle("primary", !opt.danger);
  cancel.hidden = kind === "alert";
  cancel.textContent = opt.cancel || "취소";
  return new Promise(resolve => {
    const done = v => { d.close(); resolve(v); };
    ok.onclick = () => done(kind === "prompt" ? inp.value : true);
    cancel.onclick = () => done(kind === "prompt" ? null : false);
    d.oncancel = e => { e.preventDefault(); done(kind === "prompt" ? null : kind !== "alert" ? false : undefined); };
    inp.onkeydown = e => { if(e.key === "Enter"){ e.preventDefault(); done(inp.value); } };
    d.showModal();
    if(kind === "prompt") inp.focus(); else ok.focus();
  });
}
const uiConfirm = (msg, opt) => uiAsk("confirm", msg, opt);
const uiAlert   = (msg, opt) => uiAsk("alert", msg, opt);
const uiPrompt  = (msg, value) => uiAsk("prompt", msg, {value});
/* 함수 선언으로 둔다 — 최상위 핸들러 등록이 이 줄보다 위에서도 el()을 쓴다.
   const 화살표면 TDZ 때문에 스크립트 전체가 멈춘다. */
function el(id){ return document.getElementById(id); }
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));

let PATIENTS = [], SKIPPED = [], picked = null, RULES = {}, STAGED = [], VIEW = "setup",
    FOLDER = null, REVIEW = null, HEALTH = null, CASE = null;

/* ── 저장 위치 고르기 ──────────────────────────────────────────────────────
   브라우저는 서버의 절대 경로를 모르므로 탐색을 서버에 맡긴다(/api/fs). */
async function drawRootPicker(path, host, onPick, labels){
  // `onPick` 을 주면 고른 경로를 그쪽으로 넘긴다. 안 주면 종전대로 **저장 루트**를
  // 바꾼다 — Fastest Lap 의 '저장할 폴더' 처럼 루트가 아닌 자리를 고를 때 쓴다.
  // `labels` 로 머리글·안내·확인 버튼 글을 갈아 끼운다(용도가 다르면 글도 달라야 한다).
  const L = Object.assign({title: "저장 위치 고르기", ok: "이 폴더로 지정",
    hint: "환자 폴더가 들어 있는(또는 들어갈) 폴더를 고르세요"}, labels || {});
  const d = host || el("detail");
  d.innerHTML = `<p class="empty">폴더를 읽는 중…</p>`;
  let r;
  try{ r = await api("/api/fs" + (path ? "?path=" + encodeURIComponent(path) : "")); }
  catch(e){ d.innerHTML = `<p class="err">${esc(e.message)}</p>` +
    `<p style="margin-top:12px"><button class="btn" id="pk-cancel">돌아가기</button></p>`;
    el("pk-cancel").onclick = () => closePicker(host); return; }

  d.innerHTML =
    `<div class="who">${esc(L.title)}</div>` +
    `<div class="no">${esc(L.hint)}</div>` +
    `<div class="drives" id="pk-drives"></div>` +
    `<div class="crumb"><button class="btn" id="pk-up"${r.parent ? "" : " disabled"}>▲ 상위</button>` +
      `<span class="ident">${esc(r.path)}</span></div>` +
    `<div class="dlist" id="pk-list"></div>` +
    `<p style="margin:14px 0 0; display:flex; gap:8px;">` +
      `<button class="btn primary" id="pk-ok">${esc(L.ok)}</button>` +
      `<button class="btn" id="pk-new">＋ 새 폴더</button>` +
      `<button class="btn" id="pk-cancel">취소</button></p>` +
    `<p class="err" id="pk-err"></p>`;

  const drv = el("pk-drives");
  for(const x of r.drives){
    const b = document.createElement("button");
    b.className = "btn"; b.style.padding = "4px 10px"; b.style.fontSize = "12px";
    b.textContent = x; b.onclick = () => drawRootPicker(x, host, onPick, L);
    drv.appendChild(b);
  }

  const list = el("pk-list");
  if(!r.dirs.length) list.innerHTML = `<p class="empty">하위 폴더가 없습니다</p>`;
  for(const x of r.dirs){
    const b = document.createElement("button");
    b.className = "drow"; b.textContent = "📁 " + x.name;
    b.onclick = () => drawRootPicker(x.path, host, onPick, L);
    list.appendChild(b);
  }

  el("pk-new").onclick = async () => {
    const name = (await uiPrompt("새 폴더 이름") || "").trim();
    if(!name) return;
    try{
      const res = await api("/api/fs/mkdir", {method:"POST",
        headers:{"Content-Type":"application/json"},
        body: JSON.stringify({path: r.path, name})});
      drawRootPicker(res.path, host, onPick, L);   // 만든 폴더 안으로 들어가 바로 지정할 수 있게
    }catch(e){ el("pk-err").textContent = e.message; }
  };
  el("pk-up").onclick = () => r.parent && drawRootPicker(r.parent, host, onPick, L);
  el("pk-cancel").onclick = () => closePicker(host);
  el("pk-ok").onclick = async () => {
    if(onPick){ closePicker(host); onPick(r.path); return; }
    if(!await okToDrop("저장 위치를 바꿀까요?", "바꾸기")) return;
    try{
      const res = await api("/api/root", {method:"POST",
        headers:{"Content-Type":"application/json"}, body: JSON.stringify({path: r.path})});
      closePicker(host);
      await showRoot(res.root, res.roots);
    }catch(e){ el("pk-err").textContent = e.message; }
  };
}

function closePicker(host){
  if(host){ host.hidden = true; host.innerHTML = ""; } else { drawDetail(); }
}
let ROOTS = [];

/* 저장 위치는 여러 곳을 등록해 두고 고른다. 지금 닿지 않는 곳(외장을 안 꽂았거나
   공유 폴더가 끊긴 곳)도 목록에는 남긴다 — 지워 버리면 어디에 뒀는지조차
   잊는다. 대신 고를 수는 없게 흐려 둔다. */
function drawRoots(list, current){
  if(list) ROOTS = list;
  const cur = current || (ROOTS.find(r => r.current) || {}).path || "";
  for(const r of ROOTS) r.current = (r.path === cur);
  for(const id of ["root-sel", "set-root-sel"]){
    const sel = el(id); if(!sel) continue;
    sel.innerHTML = "";
    for(const r of ROOTS){
      const op = document.createElement("option");
      op.value = r.path;
      op.textContent = r.path + (r.exists ? "" : "  · 연결 안 됨");
      op.disabled = !r.exists && !r.current;
      sel.appendChild(op);
    }
    sel.value = cur;
    sel.title = cur;
  }
  // 저장 위치 줄의 닫힌 글자 — 앞을 "…" 로 접고 끝(폴더 이름)이 보이게 얹는다 (CSS .rootshow)
  const show = el("root-show");
  if(show){
    const r = ROOTS.find(x => x.path === cur);
    show.dataset.full = cur ? cur + (r && !r.exists ? " · 연결 안 됨" : "") : "";
    fitRootShow();
  }
}

/* 저장 위치 글자를 칸 폭에 맞춘다: 넘치면 앞에서 한 글자씩 덜어내고 "…" 를 붙인다.
   CSS 만으로는 앞을 접을 수 없다(rtl 트릭은 브라우저마다 줄임표가 안 붙는다).
   글자 폭은 서브픽셀로 잰다 — 정수 폭으로는 1px 이 남아 끝이 잘린다. */
function fitRootShow(){
  const show = el("root-show"); if(!show) return;
  const full = show.dataset.full || "";
  show.textContent = full;
  if(!full) return;
  const range = document.createRange();
  const textW = () => { range.selectNodeContents(show); return range.getBoundingClientRect().width; };
  const box = show.clientWidth - 0.5;
  if(textW() <= box) return;
  let cut = 1;
  while(cut < full.length - 1){
    show.textContent = "…" + full.slice(cut);
    if(textW() <= box) break;
    cut++;
  }
}
addEventListener("resize", () => { clearTimeout(fitRootShow._t); fitRootShow._t = setTimeout(fitRootShow, 120); });

async function loadRoots(current){
  const d = await api("/api/roots").catch(() => null);
  if(d) drawRoots(d.roots, current || d.current);
}

/* 지금 보고 있는 위치를 알린다. 목록에 없는 곳이면(방금 더한 폴더) 목록을 다시 받는다. */
function setRootLabel(path){
  if(!path) return;
  if(ROOTS.some(r => r.path === path)) drawRoots(null, path);
  else loadRoots(path);
}

/* ── 설정 창 ─────────────────────────────────────────────────────────────── */
/* 설정 창의 왼쪽 목차 — 한 페이지씩 보인다. 항목의 id 는 예전 그대로다. */
function showSetPage(name){
  for(const b of document.querySelectorAll("#setnav button"))
    b.classList.toggle("on", b.dataset.page === name);
  for(const p of document.querySelectorAll("#dlg-set .setpage"))
    p.classList.toggle("on", p.dataset.page === name);
  const box = document.querySelector("#dlg-set .setpages"); if(box) box.scrollTop = 0;
}
for(const b of document.querySelectorAll("#setnav button"))
  b.onclick = () => showSetPage(b.dataset.page);

function openSettings(){
  syncThemeSeg();
  fastSyncPrefs();     // Fastest Lap 항목 — 창을 열 때마다 서버 값으로 맞춘다
  drawIdRule();
  closePicker(el("set-picker"));
  el("dlg-set").showModal();
  syncPrefs();
  loadMaint();
}

/* ── 유지관리 ─────────────────────────────────────────────────────────────
   되돌리기는 업데이트가 깨졌을 때 쓸 유일한 길이다. 삭제는 환자 자료를 기본으로
   남기고, 지우려면 확인 문구를 받는다 — 의료 기록이라 되돌릴 수 없다. */
const MB = n => (n/1048576).toFixed(0) + " MB";

async function loadMaint(){
  const u = await api("/api/update/check").catch(() => null);
  const info = el("maint-info");
  const ver = u && u.app_to && u.app_to !== u.app_from
    ? `v${u.app_from} → v${u.app_to}` : `${u && u.behind}개 변경`;
  info.textContent = u && u.ok
    ? (u.has_update ? `새 버전 있음 (${ver})` : "최신 버전입니다")
    : ((u && u.reason) || "업데이트 확인 불가");
  el("btn-rollback").hidden = !(u && u.local);
  el("uninst").hidden = true;
}

el("btn-shortcut").onclick = async () => {
  const r = await api("/api/shortcut", {method:"POST"})
    .catch(e => ({ok: false, detail: e.message}));
  uiAlert(r.ok ? `바로가기를 만들었습니다\n${r.desktop}\\CRoCs.lnk`
               : (r.detail || "만들지 못했습니다"));
};

el("btn-rollback").onclick = async () => {
  if(!await uiConfirm("직전 버전으로 되돌립니다\n업데이트가 깨졌을 때 쓰는 길입니다. 되돌린 뒤 다시 시작합니다.", {ok: "되돌리기", danger: true})) return;
  const r = await api("/api/update/rollback", {method:"POST"}).catch(() => null);
  if(!r || !r.ok){ uiAlert((r && r.detail) || "되돌리지 못했습니다"); return; }
  if(await uiConfirm(`${r.to} 로 되돌렸습니다\n지금 다시 시작할까요?`, {ok: "다시 시작"}))
    await api("/api/update/restart", {method:"POST"}).catch(() => {});
};

el("btn-uninstall").onclick = async () => {
  const v = await api("/api/uninstall/inventory").catch(() => null);
  if(!v){ uiAlert("정보를 읽지 못했습니다"); return; }
  el("uninst-inv").innerHTML =
    `지워짐 — 프로그램 <b>${v.program_dir}</b> (${MB(v.program_bytes)}, 모델 ${MB(v.weights_bytes)} 포함)<br>` +
    `&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;바탕화면 바로가기<br>` +
    `남음 &nbsp;— 환자 자료 <b>${v.data_dir}</b> (${MB(v.data_bytes)}, 환자 ${v.patients}명)`;
  // 이 PC 에 있는 도구는 **항상 묻는다.** 기록이 생기기 전에 설치한 사람이 더
  // 많아서, 기록이 있을 때만 물으면 그 사람들은 영영 못 지운다. 대신 이 프로그램이
  // 깐 것만 기본으로 체크한다.
  const opts = v.tool_options || [];
  const box = el("uninst-tools-row");
  box.hidden = !opts.length;
  box.innerHTML = opts.map(t =>
    `<label class="row" style="margin-top:4px">` +
    `<input type="checkbox" class="uninst-tool" value="${esc(t.id)}"${t.ours ? " checked" : ""}>` +
    `<span>${esc(t.name)} 도 제거` +
    (t.ours ? ` <span class="aux">— 이 프로그램이 설치했습니다</span>`
            : ` <span class="aux">— 원래 있던 것일 수 있습니다</span>`) +
    `</span></label>`).join("");
  el("uninst").hidden = false;
};

el("btn-uninstall-cancel").onclick = () => { el("uninst").hidden = true; };

el("btn-uninstall-go").onclick = async () => {
  const tools = [...document.querySelectorAll(".uninst-tool:checked")]
                  .map(x => x.value);
  const names = [...document.querySelectorAll(".uninst-tool:checked")]
                  .map(x => x.parentElement.textContent.split(" 도 제거")[0].trim());
  const body = {drop_tools: tools};
  if(!await uiConfirm("프로그램을 지웁니다\n환자 자료는 남습니다." +
              (tools.length ? `\n${names.join(" · ")} 도 제거합니다 — 다른 프로그램이 ` +
                              "쓰고 있다면 그쪽이 동작하지 않게 됩니다." : "") +
              "\n이 작업은 되돌릴 수 없습니다.", {ok: "프로그램 삭제", danger: true})) return;
  const r = await api("/api/uninstall/prepare",
                      {method:"POST", headers:{"Content-Type":"application/json"},
                       body: JSON.stringify(body)}).catch(() => null);
  if(!r || !r.ok){ uiAlert((r && r.detail) || "실패했습니다"); return; }
  await uiAlert(r.detail + "\n앱이 곧 종료됩니다.");
};
/* 개인화 — 결과물 표기·저장 구성이라 설치본 공용(settings.json)이다. */
const setPref = body =>
  api("/api/prefs", {method:"POST", headers:{"Content-Type":"application/json"},
                     body: JSON.stringify(body)}).catch(() => null);

async function syncPrefs(){
  const r = await api("/api/prefs").catch(() => null);
  const cur = (r && r.months_unit) || "int";
  for(const b of el("set-unit").children) b.setAttribute("aria-pressed", b.dataset.u === cur);
  const lf = (r && r.label_format) || "tight";
  for(const b of el("set-label").children) b.setAttribute("aria-pressed", b.dataset.f === lf);
  const cs = (r && r.copy_shapes) || "lines";
  for(const b of el("set-shapes").children) b.setAttribute("aria-pressed", b.dataset.c === cs);
  const pd = (r && r.photo_dir) || "visit";
  for(const b of el("set-photodir").children) b.setAttribute("aria-pressed", b.dataset.d === pd);
  const rd = (r && r.raw_dir) || "none";
  for(const b of el("set-rawdir").children) b.setAttribute("aria-pressed", b.dataset.d === rd);
  const ns = (r && r.note_sizes) || {};
  el("nsz-soap").value = ns.NOTE_SOAP || "";
  el("nsz-ll").value = ns.NOTE_LL || "";
  el("nsz-next").value = ns.NOTE_NEXT || "";
  const lb = LETTERBOX.replace("#", "").toUpperCase();
  for(const b of el("set-letterbox").children)
    b.setAttribute("aria-pressed", b.dataset.c === lb);
}
for(const [id, key] of [["nsz-soap", "NOTE_SOAP"], ["nsz-ll", "NOTE_LL"],
                        ["nsz-next", "NOTE_NEXT"]]){
  el(id).onchange = async e => {
    const v = parseFloat(e.target.value);
    if(!(v >= 6 && v <= 40)) return;
    await setPref({note_sizes: {[key]: v}});
    if(NOTES) loadNotes();     // 판 위 오버레이 글자 크기도 바로 따라온다
  };
}
for(const b of el("set-unit").children) b.onclick = async () => {
  await setPref({months_unit: b.dataset.u});
  syncPrefs();
  if(NOTES) loadNotes();
};
/* 여백 색 — 화면·저장 사진·PPT 가 같은 값을 쓴다. 바꾸면 판을 다시 그린다. */
for(const b of el("set-letterbox").children) b.onclick = async () => {
  const p = await setPref({letterbox_color: b.dataset.c});
  if(p && p.letterbox_color){
    LETTERBOX = "#" + p.letterbox_color;
    syncPrefs(); renderEditor(); redrawBoardSlots();
  }
};

/* 날짜/차수 표기 — 새 PPT 를 만들 때만 쓰인다. 기존 PPT 는 제 형식을 따른다. */
for(const b of el("set-label").children) b.onclick = async () => {
  await setPref({label_format: b.dataset.f});
  syncPrefs();
};
/* 직전 차수 슬라이드의 도형을 새 슬라이드로 가져올지 — 확정할 때 적용된다 */
for(const b of el("set-shapes").children) b.onclick = async () => {
  if(b.dataset.c === "all" &&
     !await uiConfirm("직전 차수 슬라이드의 도형을 전부 가져옵니다\n선·화살표·텍스트 박스를 글 내용까지 " +
              "그대로 가져옵니다.\n\n지난 차수 내용을 이어서 고쳐 쓰는 방식이라, " +
              "그 차수에만 해당하는 주석도 따라옵니다. 확정 전에 검수 화면에서 " +
              "확인해 주세요.")) return;
  await setPref({copy_shapes: b.dataset.c});
  syncPrefs();
};
/* 사진이 갈 자리 — 차수 폴더('교정번호_차수/') 또는 환자 폴더에 바로.
   다음 확정부터 적용된다. 저장 검토를 열어 둔 채로 바꿨다면 그 화면이 옛 경로를
   보여주고 있으므로 다시 받아 온다 — 본 것과 저장되는 것이 갈라지면 안 된다. */
for(const b of el("set-photodir").children) b.onclick = async () => {
  await setPref({photo_dir: b.dataset.d});
  syncPrefs();
  if(VIEW === "fin") loadPlan();
};
/* 원본 사본이 갈 자리 — 저장 안 함 · 차수 폴더('교정번호_차수_raw/') · 환자 폴더.
   '저장 안 함' 이면 원본은 어디에도 남지 않는다(확정과 함께 업로드 임시본이
   지워진다). 되돌릴 수 없는 선택이라 켤 때가 아니라 **끌 때** 한 번 확인한다. */
for(const b of el("set-rawdir").children) b.onclick = async () => {
  if(b.dataset.d === "none" &&
     !await uiConfirm("원본을 저장하지 않습니다\n" +
              "앞으로 배정되는 사진은 잘린 상태로만 남고, 잘라낸 영역은 " +
              "되돌릴 수 없습니다. 계속할까요?")) return;
  await setPref({raw_dir: b.dataset.d});
  syncPrefs();
  if(VIEW === "fin") loadPlan();
};

function syncThemeSeg(){
  const cur = document.documentElement.dataset.theme;
  for(const b of el("set-theme").children) b.setAttribute("aria-pressed", b.dataset.t === cur);
}

/* 저장 위치가 바뀌면 열려 있던 세션은 옛 경로를 가리킨다 — 서버도 함께 버린다 */
/* 서버의 세션은 이 탭만 쥐고 있다 — 탭이 닫히면(새로고침 포함) 서버에서도 버린다.
   남은 것은 업데이트 때 목록으로 보여 사람이 고른다(updateOverOpenWork). */
function closeServerSession(sid){
  if(!sid) return;
  try{ navigator.sendBeacon(`/api/session/${sid}/close`); }catch(e){}
}
// 뒤로/앞으로 캐시(persisted)에 들어가면 되돌아올 수 있으니 닫지 않는다 — 돌아오지 않으면
// 업데이트 때 목록에 남는다. 진짜로 사라질 때만 닫는다.
addEventListener("pagehide", e => { if(SESSION && !e.persisted) closeServerSession(SESSION.session_id); });

/* 확정 전 작업이 있으면 탭 닫기 · 새로고침 전에 브라우저가 한 번 묻는다. 사람이 떠나기로
   한 뒤에만 위 pagehide 가 세션을 닫는다. */
/* 담아둔 사진을 잃는 이동 앞에서 묻는다 — 작업을 버리는 길은 모두 여기를 지난다.
   담은 것이 없으면 묻지 않고 true */
async function okToDrop(ask, ok){
  return !STAGED.length ||
    await uiConfirm(`담아둔 사진 ${STAGED.length}장이 사라집니다\n${ask}`, {ok, danger: true});
}
const hasUnsaved = () => !!(SESSION && STAGED && STAGED.length);
addEventListener("beforeunload", e => {
  if(!hasUnsaved()) return;
  e.preventDefault(); e.returnValue = "";
});
/* 드롭존 밖에 사진을 떨어뜨리면 브라우저가 그 파일을 탭에 열어 작업이 사라진다 — 막는다.
   드롭존·상자는 제 핸들러에서 따로 받는다(여기서는 기본 동작만 끈다). */
addEventListener("dragover", e => {
  if(!e.defaultPrevented && e.dataTransfer) e.dataTransfer.dropEffect = "none";   // 받는 곳이 아니면 "놓을 수 없음" 표시
  e.preventDefault();
});
addEventListener("drop", e => e.preventDefault());

/* 작업 하나에 딸린 화면 상태를 비운다 — 새로 생기는 것도 **여기에만** 적는다.
   빠뜨린 것이 있으면 앞 환자의 값이 다음 환자의 덱에 들어간다(옮긴 안내선이 그랬다). */
function clearWork(){
  dropSaves();
  STAGED = []; REVIEW = null; ED.slot = null; FED.cell = null;
  NOTES = null; NOTE_DIRTY.clear();
  LINEMOVES = {}; FAST_OVERWRITE = new Set();
}

function resetSession(){
  // 이 탭이 쥐던 세션은 서버에서도 버린다 — 되찾을 길이 없는 작업이 업데이트를 막지 않게.
  // 확정을 마친 세션이면 서버가 이미 지웠으니 조용히 넘어간다.
  if(SESSION) closeServerSession(SESSION.session_id);
  SESSION = null;
  PENDING = null;           // 만드는 중이던 세션도 이 작업의 것이다
  openPatient.want = null;
  clearWork();
  boardEl.innerHTML = ""; segEl.innerHTML = "";
  setStep("setup", "", "");
  ["pre","proc","fin"].forEach(v => setStep(v, "", ""));
  picked = null;
  FINDIRS = null;           // 확정 저장만 예외 — 거기서 다시 채워 넣는다
  syncFinButtons();
  syncFinDirButtons();
  exitZoom();
  PEEK.on = false; clearTimeout(PEEK.timer);
  drawPeekBadge();          // 칩과 판 위 안내를 함께 거둔다
  GRID.on = false;
  renderVisitBadges();
  syncTabs();
}

/* 환자를 연다 — 차수 이력이 아직 없으면 **여기서** 덱을 읽는다.

   시작 화면은 폴더 이름만 보고 지나간다. 환자마다 덱을 여는 것이 목록이 뜨는
   시간의 대부분이었는데(환자 8명에 0.8초, 100명이면 10초), 정작 차수가 필요한
   순간은 그 환자를 열었을 때 하나뿐이다. 한 번 읽은 덱은 서버가 기억하므로
   다음부터는 목록에도 그냥 실려 온다. */
async function openPatient(folder){
  const at = () => PATIENTS.findIndex(x => x.folder === folder);
  if(at() < 0) return null;
  openPatient.want = folder;               // 마지막에 누른 환자만 연다 — 느린 덱의 늦은 답이 선택을 되돌리지 않게
  if(PATIENTS[at()].pending){
    // 못 읽어도 환자는 연다 — 차수 칸만 빈 채로
    const got = await api("/api/patient?folder=" + encodeURIComponent(folder)).catch(() => null);
    if(openPatient.want !== folder || at() < 0) return null;
    if(got) PATIENTS[at()] = got;
  }
  picked = PATIENTS[at()];
  const row = el("plist").querySelector(`.prow[data-folder="${CSS.escape(folder)}"]`);
  if(row) row.innerHTML = rowHtml(picked);
  drawList();
  drawDetail();
  syncFinDirButtons();      // 환자 폴더는 계획 없이도 열 수 있다
  return picked;
}

async function loadPatients(){
  try{
    const d = await api("/api/patients");
    PATIENTS = d.patients; RULES = d.rules;
    setRootLabel(d.root);
    SKIPPED = d.skipped;
    drawList();
  }catch(e){ el("plist").innerHTML = `<p class="empty">목록을 불러오지 못했습니다<br>${esc(e.message)}</p>`; }
}

/* 목록 정렬 — 폴더 이름/폴더 수정 시각 기준. 선택은 브라우저에 남는다. */
/* 이름 비교기. **번호를 사람이 세는 순서로** 본다 — 그러지 않으면 폴더 이름의
   숫자가 글자로 비교되어 `1, 10, 100, 11, 2` 가 된다(0 을 채워 둔 곳만 우연히
   맞았다). 이름 안의 교정번호도 같이 제대로 선다.

   Collator 를 **한 번 만들어 둔다**: `localeCompare` 는 부를 때마다 안에서
   collator 를 새로 만드는데, 여기는 검색어를 한 글자 칠 때마다 목록 전체를 다시
   정렬하는 자리다. 만들어 두면 종전보다도 빠르다(환자 800명 0.50ms → 0.08ms). */
const NAME_ORDER = new Intl.Collator("ko", {numeric: true});

function sortRows(rows){
  const mode = (el("sort") && el("sort").value) || "new";
  const byName = (a, b) => NAME_ORDER.compare(a.folder, b.folder);
  const byDate = (a, b) => (a.updated || "").localeCompare(b.updated || "") || byName(a, b);
  const cmp = mode === "old" ? byDate
            : mode === "az"  ? byName
            : mode === "za"  ? (a, b) => byName(b, a)
            : (a, b) => byDate(b, a);          // 최신순(기본)
  return rows.slice().sort(cmp);
}

function drawList(){
  const terms = el("find").value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const hay = p => `${p.folder} ${p.name || ""} ${p.ortho_id || ""} ${p.hospital_id || ""}`.toLowerCase();
  const rows = sortRows(PATIENTS.filter(p => terms.every(t => hay(p).includes(t))));
  const box = el("plist"); box.innerHTML = "";
  if(!rows.length){
    box.innerHTML = `<p class="empty">${PATIENTS.length ? "검색 결과가 없습니다" : "등록된 환자가 없습니다"}<br>새 환자로 시작하세요</p>`;
    return;
  }
  for(const p of rows){
    const b = document.createElement("button");
    b.className = "prow";
    b.setAttribute("aria-pressed", picked?.folder === p.folder);
    b.dataset.folder = p.folder;
    b.innerHTML = rowHtml(p);
    b.onclick = async () => {
      if(picked && picked.folder !== p.folder && !await okToDrop("다른 환자로 넘어갈까요?", "넘어가기")) return;
      if(picked && picked.folder !== p.folder) resetSession();
      // 읽는 데 한 박자 걸릴 수 있다(공유 폴더면 더). 누른 줄에서 바로 알린다.
      if(p.pending) b.querySelector(".hist").innerHTML =
        `<span class="none">읽는 중…</span>`;
      openPatient(p.folder);
    };
    box.appendChild(b);
  }
  if(SKIPPED.length){
    const n = document.createElement("details");
    n.className = "skipnote";
    n.innerHTML =
      `<summary>표시하지 않은 폴더 ${SKIPPED.length}개</summary>` +
      `<ul>${SKIPPED.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` +
      `<p>폴더 이름이 등록된 이름 형식과 맞지 않음 — 설정에서 형식을 추가할 수 있습니다.</p>`;
    box.appendChild(n);
  }
}

/* ── 우측 패널: 환자 정보 + 폴더 내용 + 사진 투입 ─────────────────────────
   세션은 사진을 처음 넣을 때 만들어진다. 목록을 훑는 것만으로 임시폴더가
   쌓이지 않게, 그리고 "시작" 버튼을 따로 누를 일이 없게. */
/* 차수 이력 한 줄: 첫 차수와 마지막 차수만, 각자의 날짜와 함께.
   그 사이는 …으로 접는다 — 목록에서 알아야 할 건 "언제 시작해서 언제까지"다. */
/* 차수를 병원이 적는 대로 보여 준다. 앱 안에서는 언제나 글자(A, B …)다 */
const numStyle = p => !!(p && p.style && p.style.visit === "num");
const visitNo = L => { const z = L.length - L.replace(/^Z+/, "").length, r = L.slice(z); return 26 * z + [...r].reduce((n, c) => n * 26 + c.charCodeAt(0) - 64, 0); };
const visitLetter = n => "Z".repeat(Math.floor((n - 1) / 26)) + String.fromCharCode(65 + (n - 1) % 26);
const vn = (L, p = SESSION || picked) => numStyle(p) && /^[A-Z]+$/.test(L || "") ? String(visitNo(L)) : L;
function visitLine(p){
  // 아직 덱을 열지 않은 줄은 **아무 말도 하지 않는다** — "기록 없음" 은 확인된
  // 사실이고 아직 안 본 것과 섞이면 안 된다. 읽히면 그 자리에 이력이 생긴다.
  if(p.pending) return "";
  const v = p.visits, dt = p.visit_dates || {};
  const warn = (v.length && !p.ppt) ? ` <span class="wn">· PPT 없음</span>` : "";
  const d = L => (dt[L] || "—").replace(/^20/, "");
  if(!v.length) return `<span class="none">기록 없음 · 초진</span>` + warn;
  const one = L => `<b>${vn(L, p)}</b> ${d(L)}`;
  if(v.length === 1) return one(v[0]) + " · 1회" + warn;
  return `${one(v[0])}<span class="ar">→</span>${one(v[v.length - 1])} · ${v.length}회` + warn;
}
/* 다음 차수 칩 — 읽은 뒤에만. 초진(A)은 회색으로 구분한다. */
function nextChip(p){
  if(p.pending || !p.next_visit) return "";
  const first = !(p.visits || []).length;
  return `<span class="nx${first ? " first" : ""}">${vn(p.next_visit, p)}<small>${first ? "초진" : "다음"}</small></span>`;
}
function rowHtml(p){
  const nm = p.name ? `${esc(p.name)}<span>${esc(p.ortho_id || "")}</span>` : esc(p.folder);
  return `<span class="nm">${nm}</span>${nextChip(p)}` +
    `<span class="hist">${visitLine(p)}</span>` +
    (p.name ? `<span class="fd" title="폴더 이름">${esc(p.folder)}</span>` : "");
}

function drawDetail(){
  const p = picked, d = el("detail");
  if(!p){
    // fast 모드는 환자 없이도 진행할 수 있다 — 저장 폴더 이름을 직접 적는다.
    if(FAST){ d.innerHTML = fastFolderHtml(); fastBindZones(); drawStaged(); return; }
    d.innerHTML = `<div class="sec"><p class="empty">왼쪽에서 환자를 고르거나<br><b>＋ 새 환자</b>로 등록하세요</p></div>`;
    return;
  }
  const V = p.next_visit;
  const n = RULES.slots || 5;
  const first = shotName(p.ortho_id, vn(V, p), 1), last = shotName(p.ortho_id, vn(V, p), n);
  const lost = (p.visits.length || (p.ppt_diag || []).length) && !p.ppt;
  const prev = p.visits.length ? p.visits[p.visits.length - 1] : "";
  const ex = p.label_excluded || [];
  const warn = ex.length ? `십자뷰 없는 라벨 슬라이드 ${ex.length}장(${ex.map(x => x.slide_no).join(", ")})은 차수에서 뺐습니다`
             : p.label_fallback ? "십자뷰를 인식하지 못해 라벨 글자만으로 차수를 세었습니다 — 차수와 위치를 확인해 주세요" : "";
  const planL1 = FAST ? `${vn(V, p)} · 사진만 저장 · PPT는 만들지도 고치지도 않습니다`
    : p.ppt ? "재진 · 기존 PPT에 슬라이드 1장 추가"
    : p.visits.length ? "PPT를 새로 만들어 기록 · 정합 기준 없음"
    : "초진 · PPT를 새로 만듭니다";
  const planL2 = FAST ? `사진 <code>${esc(first)}</code> … <code>${esc(last)}</code> · 기준 사진을 넣으면 그 사진에 정합합니다`
    : p.ppt ? `<code>${esc(p.ppt)}</code>${p.suggest_after ? ` · ${p.suggest_after}번 슬라이드 뒤` : ""}${prev ? ` · 기준 직전 차수 ${vn(prev, p)}` : ""} · 사진 <code>${esc(first)}</code> … <code>${esc(last)}</code>`
    : p.visits.length ? `사진 폴더 ${p.visits.map(x => vn(x, p)).join(" · ")}는 있지만 PPT가 없어 ${vn(V, p)}부터 새 덱에 기록합니다 · 사진 <code>${esc(first)}</code> … <code>${esc(last)}</code>`
    : `케이스 양식으로 새 PPT 생성 · 사진 <code>${esc(first)}</code> … <code>${esc(last)}</code>`;

  d.innerHTML =
    `<div class="sec hero">
       <div class="idline">
         <span class="who">${esc(p.name)}</span>
         <span class="no">${[p.hospital_id, p.ortho_id].filter(Boolean).join(" · ")}</span>
         <span class="f_name" title="환자 폴더 이름">${esc(p.folder)}</span>
         <span class="rt">
           <button class="btn sm ghost" type="button" id="btn-open-here" title="탐색기에서 환자 폴더를 엽니다">${ICON.folder}폴더 열기</button>
         </span>
       </div>
       <div class="rec">
         <div class="rech"><b>내원</b><span class="cnt">${p.visits.length ? p.visits.length + "회" : "없음"}</span>
           ${FAST ? "" : `<span class="lbl">PPT 선택</span><span class="deck" id="deck-pick"><span class="deckname">${p.ppt ? esc(p.ppt) : "없음"}</span></span>`}
           ${warn ? `<span class="wn">${ICON.warn}${warn}</span>` : ""}
         </div>
         ${p.visits.length ? `<div class="recb"><div class="track" id="track"></div>` : `<div class="recb"><p class="tl-none">${p.confirm ? `<button class="btn" type="button" id="btn-confirm">PPT 확인</button>` : p.ppt ? "덱에서 차수를 읽지 못했습니다" : "기록 없음 · 초진"}</p>`}
           <div class="pvs${p.ppt ? "" : " none"}" id="pv-slides">
             <div class="pv face" title="얼굴 슬라이드"${p.ppt ? " hidden" : ""}>${p.ppt ? "" : `<span class="pvph">얼굴 슬라이드<small>초진 저장 뒤 여기에 보입니다</small></span>`}</div>
             <div class="pv" title="십자뷰 슬라이드"${p.ppt ? " hidden" : ""}>${p.ppt ? `<div class="pvgrid"></div>` : `<span class="pvph">십자뷰 슬라이드<small>초진 저장 뒤 여기에 보입니다</small></span>`}</div>
           </div>
         </div>
       </div>
       <div class="plan${FAST ? " fast" : !p.ppt && p.visits.length ? " warn" : ""}">
         <span class="l1">${planL1}</span>
         ${FAST ? `<span class="l2">${planL2}</span>` : ""}
         ${visitConfirm(p, V)}
       </div>
       ${lost ? pptLostNote(p) : ""}
     </div>

     ${FAST ? fastZonesHtml() : `
     <div class="sec">
       <h3>사진 추가 <span class="aux"><span id="stage-msg"></span>
         <button class="btn danger" type="button" id="btn-clear" hidden
                 title="담아둔 사진을 통째로 비웁니다 — 고른 환자와 차수는 그대로 둡니다">모두 지우기</button>
         <span id="staged-n"></span></span></h3>
       <div class="dzrow">
         <div class="dropzone" id="dz">
           <div class="dz-empty" id="dz-empty">
             <svg class="dz-mark" viewBox="0 0 34 34" aria-hidden="true">
               <rect x="12.4" y="0"    width="9.2" height="9.2" rx="2"/>
               <rect x="0"    y="12.4" width="9.2" height="9.2" rx="2"/>
               <rect x="12.4" y="12.4" width="9.2" height="9.2" rx="2"/>
               <rect x="24.8" y="12.4" width="9.2" height="9.2" rx="2"/>
               <rect x="12.4" y="24.8" width="9.2" height="9.2" rx="2"/>
             </svg>
             <p class="dz-main">사진을 여기에 놓으세요</p>
             <p class="dz-sub">드래그<i>·</i>Ctrl+V<i>·</i><button id="btn-pick">찾아보기</button></p>
           </div>
           <div class="thumbs" id="thumbs"></div>
           <input type="file" id="file-input" multiple accept="image/*" hidden>
         </div>
         <button class="btn primary lg" id="btn-go" disabled>자동 분류 시작 →</button>
       </div>
     </div>`}

     <div class="sec sec-folder">
       <h3>폴더 내용</h3>
       <div class="flist" id="flist"><p class="empty">읽는 중…</p></div>
     </div>`;

  loadFolder(p.folder);
  bindDrop();
  bindVisitConfirm(p);
  bindOrthoFix(p);
  drawStaged();
  drawTrack(p, V);
  const ob = el("btn-open-here"); if(ob) ob.onclick = () => openPatientDir(p.folder);
}

/* S자 타임라인 — 같은 폭의 칸이 왼쪽에서 오른쪽으로 흐르다 줄 끝에서 반원으로
   돌아 내려와 반대로 이어진다. 오늘 차수가 굵은 점. 칸 수는 폭에서 정한다. */
function drawTrack(p, V){
  const box = el("track"); if(!box) return;
  const dt = p.visit_dates || {}, sl = {};
  for(const v of (p.visit_slides || [])) (sl[v.visit] = sl[v.visit] || []).push(v.slide_no);
  const items = p.visits.map(L => ({L: vn(L, p), d: (dt[L] || "—").replace(/^20/, ""), s: sl[L], at: dt[L], cur: false}));
  items.push({L: vn(V, p), d: "오늘", cur: true});
  // clientWidth 는 좌우 padding(32+32)을 포함한다 — 칸 수는 안쪽 폭으로 센다.
  // 반원(28px)은 마지막 점 밖으로 나가지만 그 padding 안에 든다.
  const w = Math.max(160, (box.clientWidth || box.parentElement.clientWidth || 600) - 64);
  let colw = 58, per = Math.max(3, Math.floor(w / colw)), rows = Math.ceil(items.length / per);
  if(rows > 3){ colw = 47; per = Math.max(3, Math.floor(w / colw)); rows = Math.ceil(items.length / per); box.classList.add("compact"); }
  else box.classList.remove("compact");
  per = Math.ceil(items.length / rows);        // 줄마다 고르게 — 마지막 줄에 하나만 남지 않게
  box.innerHTML = "";
  for(let r = 0; r < rows; r++){
    const row = document.createElement("div"); row.className = "trow" + (r % 2 ? " rev" : "");
    row.style.width = (per * colw) + "px";
    const chunk = items.slice(r * per, (r + 1) * per);
    chunk.forEach((it, i) => {
      const dot = document.createElement("span");
      const first = i === 0, last = i === chunk.length - 1;
      dot.className = "dt" + (it.cur ? " nx" : "") +
        (r % 2 === 0 ? (first ? " lend" : "") + (last ? " rend" : "") : (first ? " rend" : "") + (last ? " lend" : "")) +
        (last && r < rows - 1 ? " turn" : "") + (first && r > 0 ? " tstart" : "");
      dot.innerHTML = `<b>${esc(it.L)}</b><i></i><small>${esc(it.d)}</small>`;
      if(it.s) dot.title = `${it.L} · ${it.at || ""} · 슬라이드 ${it.s.join(", ")}`;
      row.appendChild(dot);
    });
    box.appendChild(row);
  }
}
addEventListener("resize", () => { if(picked && el("track")) drawTrack(picked, picked.next_visit); });

/* 이어붙일 덱 고르기 — 폴더 내용을 읽은 뒤 채운다. 덱이 하나면 이름만, 둘 이상이면
   고를 수 있다. 사진을 담은 뒤에는 잠근다(세션이 그 덱 위에서 계산된 값이라). */
function drawDeckPick(d){
  const host = el("deck-pick"); if(!host || !d) return;
  const decks = d.items.filter(i => i.kind === "ppt");
  const locked = STAGED.length > 0;
  if(decks.length <= 1){
    host.innerHTML = `${ICON.deck}<span class="deckname">${decks.length ? esc(decks[0].name) : "없음 · 확정할 때 새로 만듭니다"}</span>`;
    host.classList.toggle("none", !decks.length);
    return;
  }
  host.classList.remove("none");
  host.innerHTML = `${ICON.deck}<select id="deck-sel" ${locked ? "disabled" : ""} title="${locked ? "사진을 담은 뒤에는 바꿀 수 없습니다" : "이어붙일 PPT"}">` +
    (d.ppt ? "" : `<option value="" selected>고르지 않음 · 새로 만듦</option>`) +
    decks.map(x => `<option value="${esc(x.name)}"${x.selected ? " selected" : ""}>${esc(x.name)}</option>`).join("") +
    `</select><span class="cnt">${decks.length}개 중</span>` +
    (locked ? `<span class="lk">사진을 담은 뒤에는 바꿀 수 없습니다</span>` : "");
  const sel = el("deck-sel");
  if(sel) sel.onchange = () => { if(sel.value) pickPpt(picked.folder, sel.value); };
}

el("detail").addEventListener("click", async e => {
  if(e.target.id !== "btn-confirm" || !picked) return;
  const f = picked.folder; if(await confirmDeck(f)) reread(f);
});
async function openPatientDir(folder){
  try{ await api("/api/open-dir", {method:"POST", headers:{"Content-Type":"application/json"},
        body: JSON.stringify({folder, sub: ""})}); }
  catch(e){ uiAlert(e.message || "폴더를 열지 못했습니다"); }
}

/* ── 차수 확인 줄 — 자동분류 전에 사람이 한 번 보는 곳 ─────────────────────
   값이 맞으면 그냥 진행(클릭 추가 없음), 고치면 그 값으로 세션이 열린다.
   서버가 확정 때 한 번 더 검증한다. */
function visitConfirm(p, V){
  return `<span class="ed">
    <label>이번 차수 <input id="v-letter" class="in" maxlength="3" value="${vn(V, p)}" autocomplete="off"></label>
    ${!FAST && p.ppt && p.suggest_after ? `<label>새 슬라이드는
      <input id="v-pos" class="in" type="number" min="0" max="${p.ppt_slides || 999}"
             value="${p.suggest_after}">번 뒤</label>
      <span class="vc-aux">(전체 ${p.ppt_slides || "?"}장)</span>` : ""}
    ${visitWordPick(p, V)}
    <span class="vc-err" id="vc-err"></span>
  </span>
  ${p.ppt ? `<span class="pw">${ICON.warn}PowerPoint에서 이 PPT를 닫아 주세요</span>` : ""}`;
}

function bindVisitConfirm(p){
  const L = el("v-letter"); if(!L) return;
  const check = () => {
    const t = L.value.trim().toUpperCase(), num = numStyle(p);
    L.value = t;
    const v = num ? (/^[1-9]\d*$/.test(t) ? visitLetter(+t) : "") : t;
    const msg = !/^[A-Z]{1,2}$/.test(v) ? (num ? "차수는 숫자입니다" : "차수는 영문 대문자 1~2글자입니다")
              : (p.visits || []).includes(v) ? `${t} 는 이미 있는 차수입니다` : "";
    el("vc-err").textContent = msg;
    L.classList.toggle("err", !!msg);
  };
  L.oninput = check;
  check();
}

/* 확인 줄의 값 — 세션을 열 때 서버로 넘어간다 */
/* 라벨에 쓸 낱말 — 재진 · F/U · 디본딩.

   기본값은 **마지막 십자뷰 슬라이드가 쓴 낱말**이다. 정합 기준으로 삼는 바로 그
   슬라이드라 따로 설명할 것이 없고, 한 덱 안에서 표기가 갈리지 않는다.

   표기가 차수 글자보다 **왼쪽**에 온다 — 라벨에 적히는 순서("F/U D")와 읽는 순서를
   맞춘 것이다.

   첫 차수(A)에는 안 뜬다. 그건 낱말이 아니라 "초진"이라는 한 가지뿐이다. */
function visitWordPick(p, V){
  if(V === "A" || (p.style && p.style.made)) return "";     // 직접 만든 템플릿은 적는 글을 템플릿이 정한다
  const deck = p.visit_word || "";
  const opts = (RULES.visit_words || ["재진", "F/U", "디본딩"]).slice();
  // 덱이 쓰던 낱말이 목록에 없으면(대소문자가 다르다든지) 그걸 그대로 넣어 준다 —
  // 고르지 않았는데 표기가 슬그머니 바뀌면 안 된다.
  if(deck && !opts.some(w => w.toLowerCase() === deck.toLowerCase())) opts.unshift(deck);
  const want = deck || opts[0];
  return `<label>표기 <select id="v-word">` +
    opts.map(w => `<option value="${esc(w)}"${w === want ? " selected" : ""}>${esc(w)}</option>`).join("") +
    `</select></label>`;
}

function visitOverride(){
  const out = {};
  const L = el("v-letter"), P = el("v-pos");
  const t = L ? L.value.trim().toUpperCase() : "", v = numStyle(picked) && /^[1-9]\d*$/.test(t) ? visitLetter(+t) : t;
  if(/^[A-Z]{1,2}$/.test(v)) out.visit = v;
  if(P && P.value !== "" && +P.value >= 0) out.insert_after = +P.value;
  const W = el("v-word");
  if(W && W.value) out.visit_word = W.value;
  return out;
}

/* PPT 를 못 찾았을 때의 **단 하나의** 안내.
   예전에는 상세 패널과 폴더 목록이 같은 사실을 따로 말했는데, 둘 다 "왜"만
   알려주고 "그래서 뭘 해야 하나"는 어느 쪽도 말하지 않았다. 구형 .ppt 만 있는
   흔한 경우를 따로 떼어 **할 일과 그 결과**를 적는다. */
function pptLostNote(p){
  const diag = p.ppt_diag || [];
  // 구형 .ppt 뿐이고 **그 이름 그대로 .pptx 로 저장하면 인식되는** 경우 —
  // 가장 흔하고, 할 일이 한 줄로 끝난다.
  const old = diag.filter(g => /\.ppt$/i.test(g.name));
  if(old.length && old.length === diag.length && old.every(g => g.convertible))
    return `<div class="note" style="margin-top:10px">
      <b>⚠ 구형 .ppt 파일만 있습니다.</b> 이 프로그램은 <b>.pptx</b> 만 열 수 있습니다.<br>
      PowerPoint 에서 열어 <b>[다른 이름으로 저장] → PowerPoint 프레젠테이션(.pptx)</b> 으로 저장해 주세요<br>
      그 파일을 찾으면 <b>새로 만들지 않고 이어서 씁니다.</b> 원본 .ppt 는 그대로 두어도 됩니다.${old.map(g =>
        `<br>· <span class="ident">${esc(g.name)}</span>`).join("")}</div>`;
  // 한쇼(.show) 뿐인 경우 — 저장 형식을 바꾸는 한 번으로 끝난다. 다만 확장자만
  // 바꿔서는 안 된다는 말을 반드시 함께 해야 한다. 겉이 같아 보여 그렇게들 한다.
  const show = diag.filter(g => /\.show$/i.test(g.name));
  if(show.length && show.length === diag.length && show.every(g => g.convertible))
    return `<div class="note" style="margin-top:10px">
      <b>⚠ 한쇼(.show) 파일만 있습니다.</b> 이 프로그램은 <b>.pptx</b> 만 열 수 있습니다.<br>
      한쇼에서 열어 <b>[파일] → [다른 이름으로 저장] → PowerPoint 문서(*.pptx)</b> 로 저장해 주세요<br>
      <b>이름만 .pptx 로 바꾸는 것으로는 안 됩니다</b> — 속이 다른 형식이라 열리지 않습니다.<br>
      그 파일을 찾으면 <b>새로 만들지 않고 이어서 씁니다.</b> 원본 .show 는 그대로 두어도 됩니다.${show.map(g =>
        `<br>· <span class="ident">${esc(g.name)}</span>`).join("")}</div>`;
  return `<div class="note" style="margin-top:10px">
    <b>PPT를 찾을 수 없어 새로 만듭니다.</b>
    ${diag.map(g => `<br>· <span class="ident">${esc(g.name)}</span> — ${esc(g.why)}`).join("")}
    ${orthoFixNote(p, diag)}
    </div>`;
}

/* 교정번호가 어긋나 덱이 기각됐을 때 — 어느 번호가 맞는지 고르게 한다.

   **폴더 이름이 신원의 출처다**: 사진 이름도 차수 폴더도 거기서 나온다. 그래서
   "덱 번호가 맞다" 는 곧 폴더 이름을 고친다는 뜻이고, "폴더 번호가 맞다" 는 그
   덱을 이 환자 것으로 지정한다는 뜻이다. 번호만 몰래 바꿔 쓰면 폴더 이름과 그
   안의 사진 이름이 서로 다른 번호를 말하게 되어, 나중에 어느 쪽이 진짜인지
   가릴 수 없다. */
function orthoFixNote(p, diag){
  const other = diag.find(g => g.ortho && g.ortho !== p.ortho_id);
  if(!other) return "";
  return `<div class="orthofix">
    <b>어느 번호가 맞습니까?</b>
    <button class="btn" data-ortho-keep="1">폴더 번호 <span class="ident">${esc(p.ortho_id)}</span> 가 맞음
      <small>이 덱을 이 환자 것으로 지정</small></button>
    <button class="btn" data-ortho-rename="${esc(other.ortho)}">덱 번호 <span class="ident">${esc(other.ortho)}</span> 가 맞음
      <small>폴더 이름을 고침</small></button>
    <span class="sub" data-ortho-pick="${esc(other.name)}"></span>
  </div>`;
}

/* 폴더 이름 고치기 — 고친 뒤 그 이름으로 다시 읽는다. 탐색기에서 하면 창을
   오가야 하고, 사본이 생기면 어느 쪽을 고쳤는지 잃는다. */
async function renameFolder(folder, suggest){
  if(STAGED.length){       // 열린 작업은 옛 이름의 폴더에 저장한다 — 이름만 바꾸면 폴더가 둘로 갈린다
    uiAlert("사진을 담은 뒤에는 폴더 이름을 바꿀 수 없습니다\n담아둔 사진을 비우거나 확정한 뒤에 바꿔 주세요.");
    return;
  }
  const name = (await uiPrompt("새 폴더 이름", suggest) || "").trim();
  if(!name || name === folder) return;
  try{
    const r = await api("/api/folder/rename", {method:"POST",
      headers:{"Content-Type":"application/json"},
      body: JSON.stringify({folder, name})});
    await loadPatients();
    await openPatient(r.folder);
  }catch(e){ uiAlert(e.message || "이름을 바꾸지 못했습니다"); }
}

/* 상세 카드 안에서만 찾는다 — 함수 선언으로 둔다(`el` 과 같은 이유: 최상위
   핸들러가 이 줄보다 위에서도 부를 수 있고, const 화살표면 TDZ 로 멈춘다). */
function detailEl(sel){ return document.querySelector(`#detail ${sel}`); }

function bindOrthoFix(p){
  const keep = detailEl("[data-ortho-keep]"), ren = detailEl("[data-ortho-rename]"),
        pick = detailEl("[data-ortho-pick]");
  if(keep && pick) keep.onclick = () => pickPpt(p.folder, pick.dataset.orthoPick);
  // 폴더 이름의 교정번호만 덱의 것으로 바꿔 제안한다. 사람이 그 자리에서 고칠 수 있다.
  if(ren) ren.onclick = () => renameFolder(
    p.folder, p.folder.replace(p.ortho_id, ren.dataset.orthoRename));
}

/* 사진 추가 섹션 제목 오른쪽에 상황을 알린다 — 진행과 오류가 같은 자리,
   색으로만 구분한다. 아래쪽에 빈 줄을 예약해 두지 않아도 된다. */
function stageMsg(text, kind){
  const n = el("stage-msg"); if(!n) return;
  n.textContent = text || "";
  n.dataset.kind = kind || "";
}

/* 확정하면 붙을 파일명. config의 photo_pattern을 그대로 쓴다. */
const shotName = (ortho, visit, i) => (RULES.photo_pattern || "{ortho_id}_{visit} ({index}).jpg")
  .replace("{ortho_id}", ortho).replace("{visit}", visit).replace("{index}", i);

/* 시작 화면 미리보기 — 슬라이드에 실린 그림이 진실이다. 서버가 PPT에서 첫
   차수 십자 5장 + 얼굴 2장을 복원해 준다. PPT를 읽지 못하면 미리보기는 없다 —
   폴더의 사진 파일을 직접 읽는 일은 하지 않는다. */
async function fillSlidePreviews(folder){
  // 내원 카드의 오른쪽 절반은 얼굴 · 십자뷰 미리보기다. 덱이 없으면(초진) 그린
  // 쪽에서 자리 표시 타일을 먼저 두었고, 덱이 있으면 여기서 채운다. Fastest Lap 도
  // 같은 카드를 쓰므로 같이 받는다 — 요청은 비동기라 진행을 막지 않고, 서버는
  // 덱 mtime 캐시로 한 번만 연다.
  const box = el("pv-slides"); if(!box || box.classList.contains("none")) return;
  let d = null;
  try{ d = await api("/api/ppt_preview?folder=" + encodeURIComponent(folder)); }
  catch(e){ d = null; }
  if(el("pv-slides") !== box) return;          // 그 사이 다른 환자를 골랐다
  if(!(d && pvRender(box, d))) pvNone(box);
}

/* 덱은 있는데 보여줄 것이 없다 — 잠겨 있거나, 십자뷰 · 얼굴 슬라이드가 없는 덱.
   빈 칸으로 두면 "왜 안 나오지?" 만 남으니 자리 표시 타일로 말한다. */
function pvNone(box){
  box.classList.add("none");
  const fb = box.querySelector(".pv.face"), cb = box.querySelector(".pv:not(.face)");
  if(fb && fb.hidden){ fb.innerHTML = `<span class="pvph">얼굴 슬라이드<small>덱에서 찾지 못했습니다</small></span>`; fb.hidden = false; }
  if(cb && cb.hidden){ cb.innerHTML = `<span class="pvph">십자뷰 슬라이드<small>덱에서 찾지 못했습니다</small></span>`; cb.hidden = false; }
}

function pvRender(box, d){
  let any = false;
  const fb = box.querySelector(".pv.face");
  if(fb && d.faces && d.faces.length){
    fb.innerHTML = d.faces.map(u => `<img src="${u}" alt="">`).join("");
    fb.hidden = false; any = true;
  }
  const grid = box.querySelector(".pvgrid");
  if(grid && d.slots){
    grid.innerHTML = "";
    for(const meta of SLOTS){
      const u = d.slots[meta.key];
      if(!u) continue;
      const im = document.createElement("img");
      im.src = u; im.alt = ""; im.style.gridArea = meta.area;
      grid.appendChild(im);
    }
    if(grid.children.length){ grid.parentElement.hidden = false; any = true; }
  }
  return any;
}

/* 폴더 내용 — 파일탐색기처럼 있는 그대로 */
async function loadFolder(folder){
  const box = el("flist"); if(!box) return;
  try{
    const d = await api("/api/folder?folder=" + encodeURIComponent(folder));
    FOLDER = d;
    drawDeckPick(d);
    fillSlidePreviews(folder);
    if(!d.items.length){ box.innerHTML = `<p class="empty">폴더가 비어 있습니다</p>`; return; }
    // 구형 .ppt 는 그 줄에만 표시한다 — 무엇을 해야 하는지는 위 안내가 말한다
    // 덱이 여럿이면 눌러서 고를 수 있다. 하나뿐이면 누를 것이 없으므로 종전 그대로.
    // **고르지 않은 덱은 언제나 누를 수 있다.** 예전에는 "덱이 여럿일 때만" 이었는데,
    // 그 전제는 하나뿐인 덱은 곧 고른 덱이라는 것이었다. 그게 깨지는 자리가 있다 —
    // 폴더 이름의 교정번호가 덱과 다르면 그 하나뿐인 덱이 **기각되어** 아무것도
    // 선택되지 않는다. 그때 누를 곳이 없으면 사람에게 남는 길은 폴더 이름을 고쳐
    // 다시 읽히는 것뿐인데, 그건 훨씬 어렵고 실제로 막혔다.
    const anySel = d.items.some(i => i.kind === "ppt" && i.selected);
    box.innerHTML = d.items.map(it =>
      `<div class="frow" data-kind="${it.kind}"${
        it.kind === "ppt" && !it.selected
          ? ` data-pick="${esc(it.name)}" title="${anySel ? "이 PPT 에 이어붙입니다"
              : "이 PPT 에 이어붙입니다 — 폴더 이름과 교정번호가 달라도 지정할 수 있습니다"}"` : ""}>` +
        `<span class="ic">${it.kind === "ppt" ? "📄" : it.kind === "deck" ? "📄"
                            : it.kind === "photo" ? "🖼" : "▫"}</span>` +
        `<span class="fn">${esc(it.name)}${it.selected ?
          ` <span class="sel">✓ 선택됨</span>` : ""}${
          /\.ppt$/i.test(it.name) ? ` <span class="old">구형</span>` : ""}${
          /\.show$/i.test(it.name) ? ` <span class="old">한쇼</span>` : ""}</span>` +
        `<span class="fs">${fmtSize(it.size)}</span>` +
      `</div>`).join("");
    for(const row of box.querySelectorAll(".frow[data-pick]"))
      row.onclick = () => pickPpt(folder, row.dataset.pick);
  }catch(e){
    FOLDER = null;
    box.innerHTML = `<p class="empty">폴더가 아직 없습니다<br>확정할 때 만들어집니다</p>`;
  }
}
/* 이어붙일 덱을 바꾼다. 고른 값은 환자별로 기억되므로 다음 차수도 이 덱으로 간다.
   차수 이력·정합 기준이 모두 이 파일에서 나오므로 목록과 상세를 다시 그린다. */
async function pickPpt(folder, name){
  if(STAGED.length){
    uiAlert("사진을 담은 뒤에는 PPT 를 바꿀 수 없습니다\n" +
            "담아둔 사진을 비우거나 확정한 뒤에 골라 주세요.");
    return;
  }
  try{
    await api("/api/folder/ppt", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({folder, ppt: name})});
    await loadPatients();
    await openPatient(folder);            // 다른 덱이니 차수도 그 덱 것으로
  }catch(e){ uiAlert(`바꾸지 못했습니다\n${e.message}`); }
}

const fmtSize = n => n < 1024 ? `${n} B`
  : n < 1048576 ? `${(n/1024).toFixed(0)} KB` : `${(n/1048576).toFixed(1)} MB`;

/* 사진 투입 — 끌어다 놓기 / 붙여넣기 / 파일 선택 */
function bindDrop(){
  if(FAST) return fastBindZones();
  const dz = el("dz"), fi = el("file-input");
  const pick = el("btn-pick"); if(pick) pick.onclick = e => { e.stopPropagation(); fi.click(); };
  dz.onclick = () => fi.click();
  fi.onchange = () => { if(fi.files.length) addFiles([...fi.files]); fi.value = ""; };
  for(const ev of ["dragover","dragenter"])
    dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.add("over"); });
  for(const ev of ["dragleave","drop"])
    dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.remove("over"); });
  dz.addEventListener("drop", e => {
    const files = [...e.dataTransfer.files].filter(f => f.type.startsWith("image/"));
    if(files.length) addFiles(files);
  });
  el("btn-go").onclick = runClassify;
  const clr = el("btn-clear"); if(clr) clr.onclick = () => clearStaged();
}

/* 담아둔 사진을 통째로 비운다.

   **묻고 지운다.** × 하나는 다시 넣기 쉽지만 서른 장을 다시 고르는 것은 그렇지
   않다. 되돌리기는 두지 않는다 — 임시 파일을 남겨 두면 상태가 두 겹이 되고
   폴더만 부푼다(`⌂ 홈화면` 도 같은 방식으로 묻는다).

   세션은 살려 둔다: 고른 환자와 차수는 그대로고 사진만 비운다. */
async function clearStaged(pool){
  const list = pool ? STAGED.filter(p => p.pool === pool) : STAGED;
  if(!list.length) return;
  const what = pool === "ref" ? "정합용 기준 사진 " : pool === "cur" ? "오늘 사진 " : "담아둔 사진 ";
  if(!await uiConfirm(`${what}${list.length}장을 모두 지웁니다\n다시 넣으려면 파일을 다시 골라야 합니다.`, {ok: "모두 지우기", danger: true})) return;
  stageMsg("지우는 중…", "busy");
  const sid = SESSION.session_id;
  try{
    const r = await api(FAST
      ? `/api/fl/photos/${sid}` + (pool ? `?pool=${pool}` : "")
      : `/api/photos/${sid}`, {method: "DELETE"});
    if(!applyState(sid, r)) return;
    stageMsg("");
    drawStaged();
    loadNotes();     // 촬영일이 사라졌다 — 노트의 날짜·개월도 다시 받는다
  }catch(e){ stageMsg(e.message, "err"); }
}

/* 지금 화면이 다루는 환자. 응답을 기다리는 사이 다른 환자로 넘어갔는지 이 값으로 안다 —
   늦게 온 앞 환자의 세션을 그대로 열면 뒤 환자의 사진이 앞 환자 작업에 섞인다. */
const sessionWho = () => picked ? picked.folder : "";
let PENDING = null;                    // 만드는 중인 세션 {who, job}
function ensureSession(){
  // 세션을 만드는 중에 또 부르면(기준·오늘 칸에 연달아 떨어뜨림) 같은 약속을 기다린다
  const who = sessionWho();
  if(PENDING?.who !== who){
    const mine = PENDING = {who}, done = () => { if(PENDING === mine) PENDING = null; };
    mine.job = openSessionFor(mine);
    mine.job.then(done, done);
  }
  return PENDING.job;
}
async function openSessionFor(mine){
  const solo = FAST && !picked;        // 환자 없이 폴더만으로
  let body;
  if(solo){
    body = fastFolderBody();           // 폴더 이름이 없으면 여기서 멈춘다
    if(SESSION) return SESSION;        // 이미 열렸다 — 이름은 fastSyncNames 가 맞춘다
  }else{
    if(SESSION && SESSION.folder === mine.who) return SESSION;
    const err = el("vc-err");
    if(err && err.textContent) throw new Error(err.textContent);
    body = {folder: mine.who, fast: FAST, ...visitOverride()};
  }
  const send = () => api(solo ? "/api/fl/session" : "/api/session", {method:"POST",
    headers:{"Content-Type":"application/json"}, body: JSON.stringify(body)});
  let r;
  try{ r = await send(); }
  catch(e){                            // 손으로 만든 PPT — 처음 한 번만 확인받고 다시 연다
    if(e.data?.error !== "deck_confirm") throw e;
    if(!await confirmDeck(mine.who)) throw new Error("PPT 확인이 필요합니다");
    // 확인하기 전에 화면이 잡아 둔 차수 · 자리는 틀린 값이다 — 서버가 새로 센다
    body = {folder: mine.who, fast: FAST};
    r = await send();
    setTimeout(() => reread(mine.who), 0);
  }
  // 그 사이 이 작업을 떠났으면 열지 않고 서버에서도 버린다
  if(PENDING !== mine || sessionWho() !== mine.who){
    closeServerSession(r.session_id);
    throw new Error("다른 환자로 넘어가 사진을 넣지 않았습니다");
  }
  startSession(r);
  return r;
}

/* 손으로 만든 PPT 를 처음 열 때 — AI 가 알아본 것을 그림으로 보여 주고 확인받는다 */
const IO_OPT = [["io.right", "우측"], ["io.front", "정면"], ["io.left", "좌측"], ["io.upper", "상악"], ["io.lower", "하악"]];
function reread(folder){
  const p = PATIENTS.find(x => x.folder === folder); if(p) p.pending = true;
  return openPatient(folder);
}
async function confirmDeck(folder){
  const g = await api(`/api/deck/guess?folder=${encodeURIComponent(folder)}`);
  const d = document.createElement("dialog"); d.className = "modal deckdlg";
  let all = !g.slides.some(s => s.visit);
  const n = () => g.slides.filter(s => s.visit).length;
  const next = () => Math.max(0, ...g.slides.map(s => +s.visit || 0)) + 1;
  const draw = () => {
    const top = (d.querySelector(".decks") || {}).scrollTop || 0, list = g.slides.filter(s => all || s.visit || s.was);
    d.innerHTML = `<h3>${esc(g.ppt)}</h3><div class="decks">${list.map(s => `<section class="${s.visit ? "on" : ""}" data-no="${s.no}">
      <div class="dk" style="aspect-ratio:${g.ratio}">${s.photos.map(p => `<figure style="left:${p.x * 100}%;top:${p.y * 100}%;width:${p.w * 100}%;height:${p.h * 100}%"><img src="${p.src}" alt=""><select data-p="${p.id}" class="${p.tag ? "" : "none"}" ${s.visit ? "" : "disabled"}><option value="">—</option>${IO_OPT.map(([v, t]) => `<option value="${v}"${p.tag === v ? " selected" : ""}>${t}</option>`).join("")}</select></figure>`).join("")}</div>
      <div class="dr"><label><input type="checkbox" data-on ${s.visit ? "checked" : ""}> ${s.no}번 장</label><input type="number" min="1" data-n value="${s.visit || ""}" ${s.visit ? "" : "disabled"} aria-label="차수"><span>차</span><input data-d value="${esc(s.date || "")}" placeholder="24.09.26" ${s.visit ? "" : "disabled"} aria-label="날짜"></div></section>`).join("")}</div>
      <p class="err"></p><menu><button class="btn" data-all>${all ? "내원 기록만" : `전체 ${g.slides.length}장`}</button><span style="flex:1"></span><button class="btn" data-x>취소</button><button class="btn primary" data-ok ${n() ? "" : "disabled"}>${n()}장 확인</button></menu>`;
    d.querySelector(".decks").scrollTop = top;
  };
  draw(); document.body.append(d); d.showModal();
  return new Promise(res => {
    const of = e => g.slides.find(s => s.no === +e.target.closest("[data-no]").dataset.no);
    d.onchange = e => {
      const t = e.target, s = of(e);
      if("on" in t.dataset){ s.was = true; s.visit = t.checked ? next() : null; draw(); }
      else if(t.dataset.p){ for(const p of s.photos){ if(String(p.id) === t.dataset.p) p.tag = t.value; else if(t.value && p.tag === t.value) p.tag = ""; } draw(); }
      else if("n" in t.dataset) s.visit = Math.max(1, +t.value || 1);
      else if("d" in t.dataset) s.date = t.value.trim();
    };
    d.onclick = async e => {
      const b = e.target.closest("button"); if(!b) return;
      if("all" in b.dataset){ all = !all; draw(); }
      if("x" in b.dataset) d.close();
      if("ok" in b.dataset){
        try{
          await api("/api/deck/confirm", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({folder,
            visits: g.slides.filter(s => s.visit).map(s => ({no: s.no, sid: s.sid, visit: s.visit, date: s.date, photos: Object.fromEntries(s.photos.filter(p => p.tag).map(p => [p.id, p.tag]))}))})});
          d.returnValue = "ok"; d.close("ok");
        }catch(x){ d.querySelector(".err").textContent = x.message; }
      }
    };
    d.onclose = () => { d.remove(); res(d.returnValue === "ok"); };
  });
}

async function addFiles(files, pool){
  const who = sessionWho();
  stageMsg(`${files.length}장 올리는 중…`, "busy");
  try{
    const sid = (await ensureSession()).session_id;
    const fd = new FormData();
    for(const f of files) fd.append("files", f);
    const r = await api(FAST ? `/api/fl/photos/${sid}?pool=${pool || "cur"}` : `/api/photos/${sid}`,
                        {method:"POST", body: fd});
    if(!applyState(sid, r)) return;   // 올리는 사이 이 작업을 떠났다 — 그 화면을 덮지 않는다
    drawStaged();
    // 열지 못한 파일은 말해 준다 — 조용히 빼면 사진이 빠진 줄 모르고 확정한다
    const bad = r.skipped || [];
    stageMsg(bad.length ? `열 수 없어 뺀 파일 ${bad.length}개 — ${bad.slice(0, 3).join(", ")}${bad.length > 3 ? " …" : ""}` : "",
             bad.length ? "err" : "");
    // 노트를 다시 받는다 — 날짜·개월은 사진 EXIF 촬영일에서 오는데, 노트는
    // 세션이 열리자마자(사진이 없을 때) 한 번 받아 두므로 여기서 갱신하지
    // 않으면 새로고침 전까지 작업일이 박혀 보인다.
    loadNotes();
  }catch(e){ if(sessionWho() === who) stageMsg(e.message, "err"); }
}

async function dropStaged(pid){
  const sid = SESSION.session_id;
  try{
    if(!applyState(sid, await api(`${FAST ? "/api/fl" : "/api"}/photos/${sid}/${pid}`, {method:"DELETE"}))) return;
    drawStaged();
    loadNotes();     // 사진이 빠지면 촬영일 최빈값도 달라질 수 있다
  }catch(e){ stageMsg(e.message, "err"); }
}

function drawStaged(){
  if(FAST) return fastDrawZones();
  const box = el("thumbs"); if(!box) return;
  const empty = el("dz-empty");
  if(empty) empty.hidden = STAGED.length > 0;
  el("dz").classList.toggle("filled", STAGED.length > 0);
  box.innerHTML = STAGED.map(p =>
    `<figure class="th"><img src="${p.card || p.thumb}" alt="" loading="lazy">` +
    `<button class="x" data-pid="${p.id}" title="빼기">×</button></figure>`).join("") +
    (STAGED.length ? `<button class="th add" id="th-add" title="사진 더 추가">＋</button>` : "");
  for(const b of box.querySelectorAll(".x"))
    b.onclick = e => { e.stopPropagation(); dropStaged(b.dataset.pid); };
  const n = el("staged-n"); if(n) n.textContent = STAGED.length ? `${STAGED.length}장` : "";
  if(FOLDER && picked && FOLDER.folder === picked.folder) drawDeckPick(FOLDER);   // 아직 앞 환자 것이면 안 그린다
  const clr = el("btn-clear"); if(clr) clr.hidden = !STAGED.length;
  // 버튼은 항상 자리를 지킨다 — 사진이 들어와도 아래 요소가 움직이지 않게
  const go = el("btn-go"); if(go) go.disabled = !STAGED.length;
  setStep("setup", STAGED.length ? "done" : "",
          SESSION ? `${SESSION.ids.name} · ${vn(SESSION.visit)}` : "");
  setStep("pre", "", STAGED.length ? `${STAGED.length}장` : "");
}

/* 새 환자 — 모달. 취소하면 보던 목록이 그대로 남는다. */
const dlg = () => el("dlg-new");
/* 환자번호 규칙 — 병원이 설정에서 정한다. 저장 위치에 함께 있어 모든 컴퓨터에 적용된다 */
const idRule = (k = "ortho") => (RULES.ids && RULES.ids[k]) || {name: "교정번호", min: RULES.ortho_digits || 5, max: RULES.ortho_digits || 5, free: false, sample: "22222"};
const ID_ROWS = {ortho: "idr", hospital: "idh"};
function drawIdRule(){
  for(const [k, p] of Object.entries(ID_ROWS)){
    const o = idRule(k); el(p + "-name").value = o.name; el(p + "-min").value = o.min; el(p + "-max").value = o.max; el(p + "-free").checked = o.free;
  }
}
async function saveIdRule(rules){
  try{
    const r = await api("/api/id-rules", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(rules)});
    await loadPatients(); drawIdRule(); await patLoad();
    el("idr-msg").textContent = `환자 ${r.read}명 읽음` + (r.skipped ? ` · 못 읽음 ${r.skipped}` : ""); el("idr-msg").className = r.skipped ? "wn" : "";
  }catch(e){ el("idr-msg").textContent = e.message; el("idr-msg").className = "wn"; }
}
el("idr-save").onclick = () => saveIdRule(Object.fromEntries(Object.entries(ID_ROWS).map(([k, p]) => [k,
  {name: el(p + "-name").value.trim(), min: +el(p + "-min").value, max: +el(p + "-max").value, free: el(p + "-free").checked}])));
el("idr-reset").onclick = () => saveIdRule({});
function openNewDialog(){
  const o = idRule(), len = o.min === o.max ? `${o.min}자리` : `${o.min}~${o.max}자리`;
  el("new-rules").textContent = RULES.ids && RULES.ids.custom ? ""
    : `한글·영문 이름 · 교정과 ${RULES.ortho_digits}자리 — 병원번호는 받지 않습니다`;
  if(RULES.ids && RULES.ids.custom) el("f-ortho-t").textContent = o.name;
  el("f-ortho").maxLength = o.max + 1;                   // 20000A 꼬리 글자 허용
  el("f-ortho").inputMode = o.free ? "text" : "numeric";
  el("f-ortho").placeholder = o.free ? len : `${len} 숫자`;
  for(const id of ["f-name","f-ortho"]) el(id).value = "";
  el("new-ok").textContent = `차수 ${vn("A", TEMPLATES.find(t => t.default))}로 시작 ▶`;
  el("new-err").textContent = "";
  syncPreview();
  dlg().showModal();
  el("f-name").focus();
}
const newIds = () => ({name: el("f-name").value.trim(),
                       ortho_id: el("f-ortho").value.trim()});
function syncPreview(){
  const v = newIds(), full = v.name && v.ortho_id;
  // 서버가 실제로 쓸 생성형(★ 형식에서 순번·병원번호를 뺀 모습)으로 보여준다 —
  // 하드코딩하면 설정에서 형식을 바꿨을 때 미리보기와 실제 폴더 이름이 갈라진다.
  const pat = (RULES && RULES.folder_pattern) || "{name}_{ortho_id}";
  el("f-preview").innerHTML = "만들어질 폴더 <b>" +
    (full ? esc(pat.replace("{name}", v.name)
                   .replace("{ortho_id}", v.ortho_id)) : "—") + "</b>";
}

async function openSession(body, errId){  // 새 환자 모달 전용
  const err = el(errId); if(err) err.textContent = "";
  try{
    // 새 환자는 이 길에서 곧바로 세션이 열린다 — 켜 둔 진행 방식을 함께 보낸다.
    const r = await api("/api/session", {method:"POST",
      headers:{"Content-Type":"application/json"},
      body: JSON.stringify({...body, fast: FAST, template: el("f-tpl").value || null})});
    dlg().close();
    startSession(r);
    picked = {folder: r.folder, name: r.ids.name, hospital_id: r.ids.hospital_id,
              ortho_id: r.ids.ortho_id, visits: r.prev_visits, next_visit: r.visit,
              ppt: r.ppt_exists ? r.folder + ".pptx" : null, updated: "—"};
    await loadPatients();
    // 목록 줄은 아직 차수를 안 읽었을 수 있다 — 여는 길은 openPatient 하나로 둔다
    if(!await openPatient(r.folder)) drawDetail();
  }catch(e){
    if(err) err.textContent = e.message;
    // 이미 있는 환자를 새로 등록하려 한 경우 — 모달을 닫고 목록에서 바로 집어준다
    if(e.data?.error === "patient_exists"){
      if(PATIENTS.some(p => p.folder === e.data.folder)){
        dlg().close();
        resetSession();
        await openPatient(e.data.folder);
        stageMsg(e.message, "err");
      }
    }
  }
}

/* 세션이 열리면 헤더와 사이드바가 실제 상태를 말하게 된다 */
function startSession(r){
  // 이전 세션의 이미지 캐시를 비운다 — 세션이 끝난 URL은 다시 조회될 수 없는
  // 죽은 키인데, Map이 쥐고 있는 한 원본(장당 수 MB)이 해제되지 않아 환자를
  // 넘어갈수록 탭 메모리가 쌓인다. 지금 세션 것만 남긴다.
  for(const url of [...imgCache.keys()]){
    if(/^\/api\/(thumb|reference)\//.test(url) && !url.includes(`/${r.session_id}/`))
      imgCache.delete(url);
  }
  if(SESSION && SESSION.session_id !== r.session_id) closeServerSession(SESSION.session_id);
  SESSION = r;
  if(r.case) CASE = r.case;        // 이 환자의 템플릿 — 장과 자리가 템플릿마다 다르다
  // 모드는 세션에 박힌다. 진행 중에 바꾸려면 세션을 버려야 한다 — 이미 잡아 둔
  // 구도·기준영상이 다른 규칙 위에서 계산된 값이기 때문이다.
  setFast(!!r.fast);
  // 세션이 만들어진 뒤에는 차수·위치를 못 바꾼다 — 세션이 이미 그 값으로 산다
  for(const id of ["v-letter", "v-pos"]){ const n = el(id); if(n) n.disabled = true; }
  // 헤더의 환자 칩은 두지 않는다 — 환자·차수는 사이드바 1단계와 화면 머리글이 말한다
  clearWork();
  syncFinButtons();
  setStep("setup", "", `${r.ids.name} · ${vn(r.visit, r)}`);
  setStep("pre",  "", r.ppt_exists ? `이전 ${r.prev_visits.map(x => vn(x, r)).join(",")}` : "");
  setStep("proc", "", "");
  setStep("fin",  "", "");
  renderVisitBadges();
  syncTabs();
}

function setStep(v, state, st){
  const n = document.querySelector(`.nav[data-view="${v}"]`);
  if(!n) return;
  n.dataset.state = state;
  n.querySelector(".st").textContent = st;
}

/* 초진/재진은 mode가 아니라 차수 글자로 판정한다 — main.py:982-985와 같은 규칙.
   mode는 'PPT를 새로 만드는가'일 뿐이라, 사진은 C차수까지 있는데 PPT만 없는 폴더도
   mode='first'가 된다. 그걸 초진이라 부르면 기록이 틀린다. */
function visitInfo(){
  if(!SESSION) return null;
  const v = SESSION.visit, prev = SESSION.prev_visits || [];
  // 환자 없이 여는 진행에는 차수가 없다. 그대로 두면 빈 글자로 "재진  · 기준 없음"
  // 이 뜬다 — 기준 사진을 제대로 주고 정합이 됐을 때도 그렇게 보인다.
  // 분류가 끝났으면 실제로 쓰인 기준. Fastest Lap 은 차수 대신 "기준"(REF_LABEL)이 온다.
  const used = REVIEW ? [...new Set(Object.values(REVIEW.slots || {})
                 .filter(p => p && p.ref_visit).map(p => p.ref_visit.replace(/\(([A-Z]+)\)/, (_, L) => `(${vn(L)})`)))] : [];
  const byRef = used.includes(REF_LABEL);
  if(!v){
    return {text: "사진만 저장", basis: used.length ? "기준 사진에 정합" : "",
            tone: used.length ? "revisit" : "first"};
  }
  const first = v === "A";
  let basis = "", tone = first ? "first" : "revisit";

  if(!first){
    if(byRef){
      basis = "기준 사진에 정합"; tone = "revisit";
    }else if(SESSION.mode !== "revisit"){
      // 사진은 있는데 PPT가 없다 — 정합할 기준 자체가 없다.
      basis = "기준 없음"; tone = "warn";
    }else{
      // 아직 정합 전이면 예상 기준을 보여 준다.
      const pick = used.length ? used
                 : [prev.length && `직전(${vn(prev[prev.length-1])})`,
                    prev.includes("A") && prev[prev.length-1] !== "A" && `초진(${vn("A")})`].filter(Boolean);
      if(pick.length) basis = "기준 " + pick.join(", ");
    }
  }
  return {text: first ? "초진" : `재진 ${vn(v)}`, basis, tone};
}

function renderVisitBadges(){
  const info = visitInfo();
  for(const id of ["pre-visit","proc-visit","fin-visit"]){
    const n = el(id); if(!n) continue;
    if(!info){ n.hidden = true; n.textContent = ""; n.removeAttribute("data-tone"); continue; }
    n.hidden = false;
    n.dataset.tone = info.tone;
    n.textContent = info.basis ? `${info.text} · ${info.basis}` : info.text;
  }
}

/* ══ FACE 배치 ═══════════════════════════════════════════════════════════════
   분류기는 얼굴을 정면/45도/측면으로 나누지 못한다. 어느 사진이 어느 슬라이드
   어느 쪽에 갈지는 사람이 정한다. 오른쪽 상자의 위는 자리(2열 = 슬라이드 좌/우),
   아래는 아직 자리를 못 잡은 사진들이고, 왼쪽 판이 그 결과를 슬라이드로 보여준다. */
const faceCells   = () => (CASE && CASE.cells)   || [];
const faceMirrors = () => (CASE && CASE.mirrors) || [];
const faceSlots   = () => (REVIEW && REVIEW.face_slots) || {};
const facePhotos  = () => (REVIEW && REVIEW.face) || [];
const facePhoto   = pid => facePhotos().find(p => p.id === pid) || otherPhotos().find(p => p.id === pid) || null;
/* 어느 상자에도 없는 사진 — 직접 넣는 칸이 있는 템플릿에서만 고를 거리로 보인다 */
function otherPhotos(){
  if(!(CASE && CASE.manual && CASE.manual.length)) return [];
  return (STAGED || []).filter(p => !p.slot || p.slot === EXTRA_BIN);
}
const EXTRA_BIN = "EXTRA";
const faceAll     = () => [...faceCells(), ...faceMirrors()];

function slideName(c){ return c.label || `슬라이드 ${c.slide}`; }
/* 파생 자리가 따라가는 원본 자리를 사람 말로 — "정면뷰 좌측(4번 슬라이드 좌측 사진)" */
function mirrorSourceName(c){
  const src = c && c.from ? cellOf(c.from) : null;
  if(!src) return c && c.from ? c.from : "";
  if(CASE.made) return `${src.slide}번 장 ${src.pos}`;
  return `${slideName(src)} ${posName(src.pos)}(${src.slide}번 슬라이드 ${posName(src.pos)} 사진)`;
}
const posName = p => CASE && CASE.made ? p : p === "L" ? "좌측" : p === "R" ? "우측" : p === "C" ? "중앙" : "전체";
/* TEMPLATE 탭은 양식에서 그대로 가져오는 슬라이드 전체를 훑는다 — 사진 자리가
   없는 장(표지·구내 개별 등)도 넘겨 보며 계측선을 손볼 수 있어야 하기 때문이다. */
const faceSlideNos = () => ((CASE && CASE.slides && CASE.slides.length)
  ? CASE.slides : [...new Set(faceAll().map(c => c.slide))].sort((a, b) => a - b));
const cellsOf = n => faceAll().filter(c => c.slide === n).sort((a, b) => a.x - b.x);
const linesOf = n => ((CASE && CASE.lines) || {})[n] || [];
const slideLabelOf = n => (((CASE && CASE.labels) || {})[n]) || "";

/* 얼굴 자리 편집기 — 구내(ED)와 같은 규약이다. dx·dy 는 백엔드와 같은 단위
   (창cm × px_per_cm = 1270px 기준)로 들고, 화면 캔버스는 그보다 작게 쓰므로
   그릴 때만 배율 k 를 곱한다. 그래서 캔버스 해상도를 바꿔도 저장값은 그대로다. */
const FED = {cell:null, dx:0, dy:0, scale:1, angle:0, bright:0,
             img:null, drag:false, lx:0, ly:0};
const faceCanvas = {};                        // cell -> 보드 캔버스
const FACE_EDIT_W = 520, FACE_CELL_W = 240;   // 캔버스 실픽셀 폭

const faceEditors  = () => (REVIEW && REVIEW.face_editors) || {};
/* 자리별 initial-fit — 프레이밍 모델이 잡아 준 첫 구도. 사람이 만진 값과 달리
   조작으로 바뀌지 않는다(서버 face_editors0). */
const faceEditors0 = () => (REVIEW && REVIEW.face_editors0) || {};
const faceEditorOf = k => faceEditors()[k] || {dx:0, dy:0, scale:1, angle:0};
const faceFraming  = () => (REVIEW && REVIEW.face_framing) || {};
const cellOf  = k => faceAll().find(c => c.cell === k) || null;
const facePpc = () => (HEALTH && HEALTH.px_per_cm) || 100;

/* 지금 보고 있는 슬라이드. 사진 자리가 없는 장도 있으므로 선택된 자리(FED.cell)
   와 따로 들고 있어야 한다 — 자리에서 슬라이드를 역산하면 표지 같은 장을 못 연다. */
let FSLIDE = null;

function ensureFocus(){
  const nos = faceSlideNos();
  if(!nos.length) return;
  // 양식의 **첫 장부터** 연다. 사진이 있는 장으로 건너뛰면 표지·환자정보 같은
  // 앞장을 한 번도 안 보고 지나치게 된다 — 거기도 사람이 채울 것이 있다.
  if(!nos.includes(FSLIDE)) FSLIDE = nos[0];
  // 이 슬라이드에 사진 자리가 있으면 하나 켜 둔다(없으면 선만 있는 장이다).
  // 파생 자리뿐인 장(10·11)은 그 파생 자리를 켠다 — 슬라이드 4 왼쪽을 따라간
  // 구도가 편집기에 그대로 보이고, 손잡이는 잠긴다. 예전에는 아무것도 안 켜서
  // 직전 장의 그림이 남거나(옛 화면) 검게 비었다(개편 첫 판).
  const all = cellsOf(FSLIDE), own = all.filter(c => !c.from);
  const here = own.length ? own : all;
  if(!here.some(c => c.cell === FED.cell)){
    const slots = faceSlots();
    FED.cell = (here.find(c => slots[c.cell]) || here[0] || {}).cell || null;
  }
}

function drawFaceSeg(){
  const seg = el("face-seg"), slots = faceSlots();
  seg.innerHTML = "";
  for(const n of faceSlideNos()){
    const row = cellsOf(n), nl = linesOf(n).length;
    const done = row.filter(c => slots[c.cell]).length;
    const g = document.createElement("button");
    g.textContent = n;
    const what = [slideLabelOf(n),
                  row.length ? `사진 ${done}/${row.length}` : "",
                  nl ? `선 ${nl}` : ""].filter(Boolean).join(" · ");
    g.title = `슬라이드 ${n}${what ? " — " + what : ""}`;
    // 채울 자리가 있는 장만 '다 됐다'를 표시한다(선만 있는 장은 해당 없음)
    g.className = row.length && done === row.length ? "done" : "";
    g.setAttribute("aria-pressed", String(n === FSLIDE));
    g.onclick = () => { FSLIDE = n; FED.cell = null; drawFace(); };
    seg.appendChild(g);
  }
}

/* 지금 보고 있는 슬라이드. 자리를 고르면 따라 바뀌므로 따로 들고 있지 않는다. */
/* 캔버스를 자리 비율로 맞추고, 백엔드 픽셀 → 캔버스 픽셀 배율 k 를 돌려준다.

   해상도는 **화면에 실제로 보이는 크기 × 화면 배율**로 잡는다. 상수로 박아 두면
   판이 커지거나 HiDPI 화면에서 그만큼 뿌예진다(원본 사진은 /api/thumb 이 원본
   그대로 주므로 손실은 여기서만 생긴다). 창의 렌더 해상도(c.w × px_per_cm)를
   넘겨 봐야 화면에서 더 보이지 않으므로 거기서 자른다. */
function faceFit(cv, c, fallbackW){
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const css = cv.clientWidth || fallbackW;
  const w = Math.max(1, Math.round(Math.min(css * dpr, c.w * facePpc())));
  const h = Math.max(1, Math.round(c.h / c.w * w));
  if(cv.width !== w || cv.height !== h){ cv.width = w; cv.height = h; }
  return {w, h, k: w / (c.w * facePpc())};
}

function drawFaceComposite(ctx, W, H, img, st, k, border, flipV, bright, fill){
  ctx.clearRect(0, 0, W, H); ctx.fillStyle = fill || LETTERBOX; ctx.fillRect(0, 0, W, H);
  if(img){
    // 6000x4000을 한 번에 줄여 그리므로 보간 품질을 명시한다(기본값은 브라우저마다 다르다)
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.save(); ctx.filter = brightFilter(bright);
    ctx.translate(W / 2 + st.dx * k, H / 2 + st.dy * k);
    ctx.rotate(st.angle * Math.PI / 180); ctx.scale(st.scale, st.scale);
    if(flipV) ctx.scale(1, -1);        // 교합면은 뒤집어 본다 (drawComposite 와 같은 규약)
    coverDraw(ctx, img, W, H); ctx.restore();
  }
  if(border){
    ctx.strokeStyle = "rgba(61,144,240,.65)"; ctx.lineWidth = 2;
    ctx.strokeRect(1, 1, W - 2, H - 2);
  }
}

/* 사용자가 만든 템플릿의 바탕 — 배경색 · 글 · 선 · 로고. 사진 칸은 그 위에 따로 얹는다.
   글에는 지금 환자의 값이 들어간다(서버가 준 tokens). */
function drawArt(host, n){
  const art = CASE && CASE.made && (CASE.art || {})[n];
  host.querySelectorAll(":scope > .art").forEach(x => x.remove());
  if(!art) return;
  const layer = (els, top) => {
    const d = document.createElement("div"); d.className = "art" + (top ? " top" : "");
    d.innerHTML = CrocsSlide.svg({els}, {size: [CASE.slide_w, CASE.slide_h], pal: {...CASE.palette, bg: art.bg}, clear: top,
      logos: BRAND, photos: false, values: (NOTES && NOTES.tokens) || {}});
    return d;
  };
  host.prepend(layer(art.els, false));
  if((art.top || []).length) host.append(layer(art.top, true));
}
const artBg = n => { const a = CASE && CASE.made && (CASE.art || {})[n]; return a ? "#" + a.bg : null; };
/* 차수 장의 구내 말고 다른 칸(파노라마 · 얼굴). 구내 판에서는 보기만 하고, 누르면 그 칸을 고치러 간다 */
async function drawBoardExtras(){
  for(const c of cellsOf(CASE.main)){
    const pid = faceSlots()[c.cell], p = pid ? facePhoto(pid) : null;
    const d = document.createElement("button"); d.type = "button"; d.className = "iocell xcell" + (p ? "" : " empty");
    d.style.cssText = `left:${c.x / CASE.slide_w * 100}%;top:${c.y / CASE.slide_h * 100}%;width:${c.w / CASE.slide_w * 100}%;height:${c.h / CASE.slide_h * 100}%`;
    d.onclick = () => { FSLIDE = CASE.main; FED.cell = c.cell; showTab("face"); };
    if(p){
      const cv = document.createElement("canvas"); d.appendChild(cv); boardEl.appendChild(d);
      const {w, h, k} = faceFit(cv, c, FACE_CELL_W);
      drawFaceComposite(cv.getContext("2d"), w, h, await getImg(p.thumb), faceEditorOf(c.cell), k, false, false, p.brightness, isManualTag(c) ? artBg(c.slide) : null);
    }else{ d.textContent = posName(c.pos); boardEl.appendChild(d); }
  }
}
function recallCell(r){
  const d = document.createElement("div"); d.className = "iocell empty recall"; d.textContent = r.label;
  d.style.cssText = `left:${r.x / CASE.slide_w * 100}%;top:${r.y / CASE.slide_h * 100}%;width:${r.w / CASE.slide_w * 100}%;height:${r.h / CASE.slide_h * 100}%`;
  if(SESSION && SESSION.mode !== "first" && r.cell){          // 재진이면 저장될 초진 사진을 그대로 보인다
    const im = new Image(); im.alt = r.label;
    im.onload = () => { d.textContent = ""; d.classList.remove("empty"); d.appendChild(im); };
    im.src = `/api/recall/${SESSION.session_id}/${encodeURIComponent(r.cell)}`;
  }
  return d;
}
let BRAND = {};
api("/api/templates").then(t => {
  for(const k of t.logos) BRAND[k] = `/api/brand/${k}.png?t=${t.logo_at[k]}`;
  TEMPLATES = t.templates; drawTplSelect();
}).catch(() => {});
let TEMPLATES = [];
/* 새 환자 창의 템플릿. 하나뿐이면 고를 것이 없으므로 숨긴다 */
function drawTplSelect(){
  el("f-tpl-row").hidden = TEMPLATES.length < 2;
  el("f-tpl").innerHTML = TEMPLATES.map(t => `<option value="${esc(t.id)}"${t.default ? " selected" : ""}>${esc(t.name)}</option>`).join("");
}

/* ── 구내 한 장짜리 슬라이드(12~16) ──────────────────────────────────────────
   여기는 **배정하는 자리가 아니다.** 구내 검수에서 정한 대표 사진과 구도가 그대로
   온다. 그래도 그려야 한다 — 안 그리면 그 장이 새까맣고, 사진이 안 들어간 것처럼
   보인다.

   창이 십자뷰 슬롯보다 3배 크다. 편집값 dx·dy 는 창 기준의 절대량이라 창 폭
   비율만큼 같이 키워야 잘린 영역이 같아진다 — 백엔드 `_place_intraoral` 과 같은
   환산이다. 여기와 결과물이 어긋나면 미리보기가 거짓말을 하는 것이다. */
const ioCells = () => (CASE && CASE.intraoral) || [];
const ioCanvas = {};

async function renderIoCell(slot){
  const cv = ioCanvas[slot]; if(!cv) return;
  const c = ioCells().find(x => x.slot === slot), p = primaryOf(slot), win = slotWindow(slot);
  if(!c || !p || !win) return;
  const {w, h, k} = faceFit(cv, c, FACE_CELL_W);
  const r = c.w / win.w;                         // 슬롯 창 → 이 창
  const st = {dx: p.editor.dx * r, dy: p.editor.dy * r,
              scale: p.editor.scale, angle: p.editor.angle};
  drawFaceComposite(cv.getContext("2d"), w, h, await getImg(p.thumb), st, k, false,
                    p.flip_v, p.brightness);
}

function drawIoCells(sheet, n){
  for(const c of ioCells()){
    if(c.slide !== n) continue;
    const p = primaryOf(c.slot);
    const d = document.createElement("div");
    d.className = "iocell" + (p ? "" : " empty");
    d.style.left   = `${c.x / CASE.slide_w * 100}%`;
    d.style.top    = `${c.y / CASE.slide_h * 100}%`;
    d.style.width  = `${c.w / CASE.slide_w * 100}%`;
    d.style.height = `${c.h / CASE.slide_h * 100}%`;
    d.title = "구내 검수에서 정한 사진이 그대로 들어갑니다";
    if(p){
      const cv = document.createElement("canvas");
      d.appendChild(cv); ioCanvas[c.slot] = cv;
      renderIoCell(c.slot);
    } else {
      d.textContent = "구내 사진이 아직 없습니다";
    }
    const tag = document.createElement("span");
    tag.className = "tag";
    tag.textContent = (SLOTS.find(s => s.key === c.slot) || {}).nm || c.slot;
    d.appendChild(tag);
    sheet.appendChild(d);
  }
}

async function renderFaceCell(key){
  const cv = faceCanvas[key], c = cellOf(key); if(!cv || !c) return;
  const pid = faceSlots()[key], p = pid ? facePhoto(pid) : null;
  const {w, h, k} = faceFit(cv, c, FACE_CELL_W);
  // 편집 중인 자리는 아직 저장 전 값이 있으므로 FED 를 그대로 쓴다
  const st = key === FED.cell ? FED : faceEditorOf(key);
  const ctx = cv.getContext("2d");
  drawFaceComposite(ctx, w, h, p ? await getImg(p.thumb) : null, st, k, false,
                    false, p ? p.brightness : 0, isManualTag(c) ? artBg(c.slide) : null);
  // 슬라이드 뷰에도 같은 격자를 얹는다 — 이 판은 **슬라이드의 축소판**이라,
  // 편집기에서 맞춘 구도가 실제 장에서 어떻게 앉는지 여기서 확인하게 된다.
  // 사진이 없는 빈 자리와 파생 자리(10·11)는 그대로 둔다: 잴 것이 없거나
  // 여기서 고칠 수 없는 자리다(파생 장에는 양식 계측선이 이미 얹혀 있다).
  if(p && !c.from) paintGrid(ctx, cv, w, h, c);
}

/* 한 번에 한 슬라이드만 상대한다 — 슬라이드는 우측 상단 번호로 넘긴다.
   판은 **슬라이드 자체의 축소판**이다: 자리의 위치·크기를 template.pptx 앵커에서
   읽은 값(cm)을 슬라이드 크기로 나눈 비율로 그대로 얹는다(_face_layout_json).
   여백까지 실물과 같아서, 여기서 맞춘 그림이 슬라이드에서 어떻게 앉을지 바로 보인다. */
function drawFaceBoard(){
  const board = el("face-board"), slots = faceSlots();
  const n = FSLIDE;
  board.innerHTML = "";
  for(const k of Object.keys(faceCanvas)) delete faceCanvas[k];
  for(const k of Object.keys(ioCanvas)) delete ioCanvas[k];
  if(n === null){ board.textContent = "슬라이드가 없습니다"; return; }
  const row = cellsOf(n);
  const sheet = document.createElement("div");
  sheet.className = "fsheet" + (CASE.made ? " free" : "");
  sheet.style.aspectRatio = `${CASE.slide_w}/${CASE.slide_h}`;
  sheet.style.setProperty("--ar", CASE.slide_w / CASE.slide_h);
  for(const r of (CASE.recall || []).filter(x => x.slide === n)) sheet.appendChild(recallCell(r));
  for(const c of row){
    const p = slots[c.cell] ? facePhoto(slots[c.cell]) : null;
    const b = document.createElement("button");
    b.type = "button";
    b.className = "fcell" + (p ? "" : " empty") + (c.from ? " derived" : "") +
                  (c.cell === FED.cell ? " on" : "");
    b.dataset.cell = c.cell;
    b.style.left   = `${c.x / CASE.slide_w * 100}%`;
    b.style.top    = `${c.y / CASE.slide_h * 100}%`;
    b.style.width  = `${c.w / CASE.slide_w * 100}%`;
    b.style.height = `${c.h / CASE.slide_h * 100}%`;
    b.title = c.from ? `${slideName(c)} — ${mirrorSourceName(c)}에 연동됩니다. 그 자리를 고치면 여기도 같이 바뀝니다`
                     : `${slideName(c)} ${posName(c.pos)}`;
    if(p){
      const cv = document.createElement("canvas");
      b.appendChild(cv); faceCanvas[c.cell] = cv;
      renderFaceCell(c.cell);
    } else {
      b.appendChild(document.createTextNode("여기에 넣기"));
    }
    b.insertAdjacentHTML("beforeend",
      `<span class="tag">${c.from ? "←" : ""}${posName(c.pos)}</span>`);
    b.onclick = () => pickFace(c.cell);
    if(!c.from){
      b.ondragover  = e => { e.preventDefault(); b.classList.add("over"); };
      b.ondragleave = () => b.classList.remove("over");
      b.ondrop = e => {
        e.preventDefault(); b.classList.remove("over");
        const pid = e.dataTransfer.getData("text/plain");
        if(pid) assignFace(c.cell, pid);
      };
    }
    sheet.appendChild(b);
  }
  // 양식 도형(캡션 띠)을 사진 위에 얹는다. 이걸 빼고 그리면 사진이 다 보이는
  // 것처럼 착각하게 되는데, 실제로는 가려지므로 얼굴을 그만큼 올려 잡아야 한다.
  for(const r of (CASE.overlays || {})[n] || []){
    const m = document.createElement("div");
    m.className = "fmask";
    m.style.left   = `${r.x / CASE.slide_w * 100}%`;
    m.style.top    = `${r.y / CASE.slide_h * 100}%`;
    m.style.width  = `${r.w / CASE.slide_w * 100}%`;
    m.style.height = `${r.h / CASE.slide_h * 100}%`;
    m.title = "양식의 검은 띠 — 슬라이드에서는 사진이 여기 가려집니다";
    sheet.appendChild(m);
  }
  drawIoCells(sheet, n);
  drawSlideLines(sheet, n);
  drawArt(sheet, n);
  board.appendChild(sheet);
  drawInfoBoxes();
  // DOM 에 붙은 뒤에야 clientWidth 가 잡힌다 — 실제 표시 크기로 다시 그린다
  for(const k of Object.keys(faceCanvas)) renderFaceCell(k);
  for(const k of Object.keys(ioCanvas)) renderIoCell(k);
}

/* ── 양식 첫 장(환자정보) ─────────────────────────────────────────────────────
   사진 자리가 없는 장이라 판이 새까맣게 비어 보인다. **확정 뒤 실제로 적힐 글**을
   그대로 얹어, 무엇이 들어가는 장인지 보이게 하고 눌러서 고칠 수 있게 한다.
   자리·글꼴은 양식에서 읽은 값이라 슬라이드에서 앉을 모습 그대로다. */
const infoCfg     = () => (NOTES && NOTES.patient_info) || null;
const infoSlideOn = () => { const i = infoCfg(); return !!(i && i.enabled && FSLIDE === i.slide); };

function drawInfoBoxes(){
  const board = el("face-board"); if(!board) return;
  const sheet = board.querySelector(".fsheet"); if(!sheet) return;
  drawArt(sheet, FSLIDE);             // 칸에 적은 값이 바탕의 글에도 바로 보인다
  let layer = sheet.querySelector(".finfo");
  if(!infoSlideOn()){ if(layer) layer.remove(); return; }
  if(!layer){ layer = document.createElement("div"); layer.className = "finfo"; sheet.appendChild(layer); }
  const info = infoCfg();
  layer.innerHTML = "";
  for(const [name, b] of Object.entries(info.boxes || {})){
    const hot = !!b.editable;
    const d = document.createElement(hot ? "button" : "div");
    if(hot){ d.type = "button"; d.title = "눌러서 고치기"; d.onclick = showInfoDock; }
    d.className = "fnote" + (hot ? " on" : "");
    d.style.left   = `${b.x / CASE.slide_w * 100}%`;
    d.style.top    = `${b.y / CASE.slide_h * 100}%`;
    d.style.width  = `${b.w / CASE.slide_w * 100}%`;
    d.style.height = `${b.h / CASE.slide_h * 100}%`;
    const f = b.font || {};
    if(f.size_pt) d.style.setProperty("--nt-pt", f.size_pt);
    if(f.color) d.style.setProperty("--nt-ink", `#${f.color}`);
    if(f.bold) d.style.setProperty("--nt-w", "700");
    d.appendChild(document.createTextNode((info.preview || {})[name] ?? b.text ?? ""));
    layer.appendChild(d);
  }
}

/* TEMPLATE 의 dock 을 사진 편집기 ↔ 환자정보 칸으로 바꾼다.
   환자정보 장에는 사진 자리가 없어 노브를 띄워 봐야 쓸 데가 없다. */
function drawInfoDock(){
  const photo = el("face-dock-photo"), note = el("face-dock-note");
  if(!photo || !note) return;
  const on = infoSlideOn();
  photo.hidden = on && !cellsOf(FSLIDE).length; note.hidden = !on;      // 사진과 글이 함께 있는 장은 둘 다 보인다
  if(!on) return;
  if(photo.hidden) el("face-dock-title").firstChild.textContent = CASE.made ? slideLabelOf(FSLIDE) : "환자정보 · 첫 슬라이드";
  const box = el("fi-fields"), sub = el("fi-sub");
  const keys = (infoCfg().fields) || [];
  const tip = el("fi-tip"); if(tip) tip.hidden = !!CASE.made;
  sub.textContent = keys.length ? "이 칸들이 왼쪽 장에 적힙니다" : "채울 칸이 없습니다";
  box.innerHTML = "";
  for(const k of keys){
    const f = (NOTES.fields || []).find(x => x.key === k);
    if(f) box.appendChild(noteFieldRow(f));
  }
}

function showInfoDock(){
  drawInfoDock();
  el("fi-fields").querySelector("input,textarea")?.focus();
}

/* 파생 자리(10·11)는 볼 수만 있다 — 슬라이드 4 좌측을 그대로 따라가므로
   여기서 고쳐 봐야 다음 새로고침에 되돌아온다. 조작부를 잠가 그 사실을 알린다. */
function setFaceKnobsEnabled(on){
  for(const id of ["fed-angle", "fed-scale", "fed-tx", "fed-ty",
                   "fed-reset", "fed-reset-raw",
                   "fed-bright", "fv-bright", "fv-bright-dn", "fv-bright-up",
                   "fv-angle", "fv-scale", "fv-tx", "fv-ty",
                   "fv-angle-dn", "fv-angle-up", "fv-scale-dn", "fv-scale-up",
                   "fv-tx-dn", "fv-tx-up", "fv-ty-dn", "fv-ty-up"])
    el(id).disabled = !on;
  el("face-canvas").style.cursor = on ? "move" : "default";
}

/* 양식의 계측선을 판 위에 그리고 끌어 옮길 수 있게 한다.
   길이·각도는 그대로 두고 **자리만** 옮긴다 — 양식이 정한 기울기가 진단 기준이라
   임의로 바뀌면 안 된다. 옮긴 양(cm)만 서버에 남고 확정할 때 도형에 반영된다. */
function drawSlideLines(sheet, n){
  const list = linesOf(n); if(!list.length) return;
  const sl = CASE, W = sl.slide_w, H = sl.slide_h;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "flines");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("preserveAspectRatio", "none");
  for(const ln of list){
    const mv = LINEMOVES[ln.id] || [0, 0];
    const g = document.createElementNS(svg.namespaceURI, "g");
    g.setAttribute("class", "fline" + (LINEMOVES[ln.id] ? " moved" : ""));
    g.dataset.id = ln.id;
    // 굵은 투명선을 밑에 깔아 잡기 쉽게 한다(실제 선은 0.05cm 남짓이라 못 잡는다)
    for(const cls of ["hit", "vis"]){
      const e = document.createElementNS(svg.namespaceURI, "line");
      e.setAttribute("class", cls);
      e.setAttribute("x1", ln.x1 + mv[0]); e.setAttribute("y1", ln.y1 + mv[1]);
      e.setAttribute("x2", ln.x2 + mv[0]); e.setAttribute("y2", ln.y2 + mv[1]);
      if(cls === "vis" && ln.width_pt)
        e.setAttribute("stroke-width", (ln.width_pt * W / 720).toFixed(3));
      g.appendChild(e);
    }
    g.appendChild(document.createElementNS(svg.namespaceURI, "title"))
     .textContent = `${ln.name} — 끌어서 옮기기 · 더블클릭하면 제자리`;
    bindLineDrag(g, ln, sheet);
    svg.appendChild(g);
  }
  sheet.appendChild(svg);
}

let LINEMOVES = {};              // id -> [dx_cm, dy_cm]

function bindLineDrag(g, ln, sheet){
  let sx = 0, sy = 0, base = null;
  const cm = e => {                       // 화면 px → 슬라이드 cm
    const r = sheet.getBoundingClientRect();
    return [e.clientX / r.width * CASE.slide_w, e.clientY / r.height * CASE.slide_h];
  };
  g.addEventListener("pointerdown", e => {
    e.preventDefault(); e.stopPropagation();
    [sx, sy] = cm(e);
    base = (LINEMOVES[ln.id] || [0, 0]).slice();
    g.setPointerCapture(e.pointerId);
    g.classList.add("drag");
  });
  g.addEventListener("pointermove", e => {
    if(!base) return;
    const [x, y] = cm(e);
    LINEMOVES[ln.id] = [base[0] + x - sx, base[1] + y - sy];
    moveLineEls(g, ln);
  });
  const stop = () => {
    if(!base) return;
    base = null; g.classList.remove("drag"); g.classList.add("moved");
    queueLineSave();
  };
  g.addEventListener("pointerup", stop);
  g.addEventListener("pointercancel", stop);
  g.addEventListener("dblclick", e => {
    e.preventDefault();
    delete LINEMOVES[ln.id];
    g.classList.remove("moved"); moveLineEls(g, ln); queueLineSave();
  });
}

function moveLineEls(g, ln){
  const mv = LINEMOVES[ln.id] || [0, 0];
  for(const e of g.querySelectorAll("line")){
    e.setAttribute("x1", ln.x1 + mv[0]); e.setAttribute("y1", ln.y1 + mv[1]);
    e.setAttribute("x2", ln.x2 + mv[0]); e.setAttribute("y2", ln.y2 + mv[1]);
  }
}

function queueLineSave(){
  if(!SESSION) return;
  const moves = {};                       // 되돌린 선은 null 로 보내 서버에서도 지운다
  for(const ln of linesOf(FSLIDE)) moves[ln.id] = LINEMOVES[ln.id] || null;
  const body = {session_id: SESSION.session_id, moves}, mark = el("face-saved");
  mark.textContent = "…";
  queueSave("lines:" + FSLIDE, 300, () => sendSave("/api/lines", body, mark, e => e.message));
}

async function pickFace(key){
  const c = cellOf(key); if(!c) return;
  const moved = FSLIDE !== c.slide;          // 슬라이드가 바뀌면 판을 다시 짠다
  FSLIDE = c.slide;
  FED.cell = key;
  const st = faceEditorOf(key);
  FED.dx = st.dx; FED.dy = st.dy; FED.scale = st.scale; FED.angle = st.angle;
  const pid = faceSlots()[key];
  FED.bright = pid ? (+facePhoto(pid).brightness || 0) : 0;
  const img = pid ? await getImg(facePhoto(pid).thumb) : null;
  if(FED.cell !== key) return;
  FED.img = img;
  // 모델이 예측을 기각한 자리는 cover-fit 이라 사람이 잡아 줘야 한다 — 그 사실을 밝힌다
  const how = c.from ? ` · ${mirrorSourceName(c)}에 연동됩니다`
            : !pid ? " · 비어 있음"
            : faceFraming()[key] === "model" || isManualTag(c) ? "" : " · 자동 프레이밍 없음";
  el("face-dock-title").firstChild.textContent = `${slideName(c)} · ${posName(c.pos)}${how}`;
  if(moved){ drawFaceBoard(); drawFaceSeg(); }
  else for(const b of el("face-board").querySelectorAll(".fcell"))
    b.classList.toggle("on", b.dataset.cell === key);
  setFaceKnobsEnabled(!c.from && !!pid);
  // 케이스 덱의 얼굴 자리는 양식마다 창이 다르다 — 그 창에 맞춘다
  setMoveRange(["fed-tx", "fv-tx", "fed-ty", "fv-ty"],
               c.w * facePpc(), c.h * facePpc());
  syncFaceKnobs(); renderFaceEditor();
}

function renderFaceEditor(){
  const cv = el("face-canvas"), c = cellOf(FED.cell); if(!cv) return;
  if(!c){
    // 사진 자리가 없는 장(표지 · 계측선만 있는 장) — 직전 자리의 사진이 남지 않게 비운다
    const ctx = cv.getContext("2d");
    ctx.clearRect(0, 0, cv.width, cv.height);
    ctx.fillStyle = LETTERBOX; ctx.fillRect(0, 0, cv.width, cv.height);
    return;
  }
  // 자리 비율을 CSS 에 실어 둔다. object-fit 으로 끼워 맞추면 그려진 그림이
  // 요소 폭보다 좁아져서 드래그 환산(cv.width / cv.clientWidth)이 어긋난다.
  cv.style.aspectRatio = `${c.w}/${c.h}`;
  const {w, h, k} = faceFit(cv, c, FACE_EDIT_W);
  const ctx = cv.getContext("2d");
  drawFaceComposite(ctx, w, h, FED.img, FED, k, true, false, FED.bright, isManualTag(c) ? artBg(c.slide) : null);
  // 파생 자리(10·11 분석)에는 안 그린다 — 여기서 고칠 수 없는 자리라, 기준선만
  // 떠 있으면 "어긋나 보이는데 왜 못 고치지" 가 된다. 게다가 그 장에는 양식
  // 계측선이 이미 얹혀 있다.
  if(!c.from && faceSlots()[FED.cell]) paintGrid(ctx, cv, w, h, c);
}

/* 창 크기가 바뀌면 표시 크기도 바뀐다 — 캔버스 해상도를 다시 잡아 준다 */
let faceResizeTimer = null;
addEventListener("resize", () => {
  if(TAB !== "face" || !FED.cell) return;
  clearTimeout(faceResizeTimer);
  faceResizeTimer = setTimeout(() => {
    renderFaceEditor();
    for(const k of Object.keys(faceCanvas)) renderFaceCell(k);
  }, 150);
});

function syncFaceKnobs(){
  el("fed-angle").value = FED.angle.toFixed(1);
  el("fed-scale").value = Math.round(clamp(FED.scale, .5, 2) * 100);
  knobVal("fed-tx", FED.dx);
  knobVal("fed-ty", FED.dy);
  el("fed-bright").value = Math.round(clamp(FED.bright, -50, 50));
  setNum("fv-angle", FED.angle.toFixed(1));
  setNum("fv-scale", Math.round(FED.scale * 100));
  setNum("fv-tx", Math.round(FED.dx));
  setNum("fv-ty", Math.round(FED.dy));
  setNum("fv-bright", Math.round(FED.bright));
}

function afterFaceEdit(){
  if(REVIEW){
    (REVIEW.face_editors = REVIEW.face_editors || {})[FED.cell] =
      {dx: FED.dx, dy: FED.dy, scale: FED.scale, angle: FED.angle};
    syncMirrorEditors(FED.cell);
  }
  syncFaceKnobs(); renderFaceEditor(); renderFaceCell(FED.cell);
  saveFaceEdit();
}

/* 파생 자리(10·11)의 값을 원본 자리(4번 왼쪽)에서 환산해 둔다 — 서버 `_face_editor`
   와 같은 규칙: 비율이 같은 창이면 dx·dy 를 창 폭 비율만큼 키우고 배율·회전은 그대로.
   서버 응답을 기다리지 않고 바로 맞춰 두어야 10·11 장으로 넘어갔을 때 옛 구도가 안 보인다. */
function syncMirrorEditors(srcCell){
  const src = cellOf(srcCell); if(!src || !REVIEW || !REVIEW.face_editors) return;
  const st = REVIEW.face_editors[srcCell]; if(!st) return;
  for(const m of faceMirrors()){
    if(m.from !== srcCell) continue;
    if(Math.abs(src.w / src.h - m.w / m.h) > 1e-3) continue;
    const k = m.w / src.w;
    REVIEW.face_editors[m.cell] = {dx: st.dx * k, dy: st.dy * k, scale: st.scale, angle: st.angle};
    renderFaceCell(m.cell);
  }
}

function saveFaceEdit(){
  const cell = FED.cell; if(!cell || !SESSION) return;
  const geo = {dx: FED.dx, dy: FED.dy, scale: FED.scale, angle: FED.angle};
  const body = {session_id: SESSION.session_id, cell, ...geo};
  el("face-saved").textContent = "…";
  queueSave("face:" + cell, 200, async () => {
    const r = await sendSave("/api/face/adjust", body, el("face-saved"));
    if(!r || !REVIEW) return;
    // 서버가 cover 조건으로 배율을 되돌릴 수 있다 — 창에 빈틈이 생기지 않게
    const eds = REVIEW.face_editors = REVIEW.face_editors || {}, st = eds[cell];
    if(st && r.clamped_scale && Math.abs(r.clamped_scale - geo.scale) > 1e-6 && st.scale === geo.scale){
      st.scale = r.clamped_scale;
      if(FED.cell === cell){ FED.scale = st.scale; syncFaceKnobs(); renderFaceEditor(); }
      renderFaceCell(cell);
    }
    // 이 자리의 파생 자리(10·11)만 서버 환산값으로 — 다른 자리의 화면 값은 건드리지 않는다
    for(const m of faceMirrors()) if(m.from === cell && r.face_editors && r.face_editors[m.cell]){
      eds[m.cell] = r.face_editors[m.cell]; renderFaceCell(m.cell);
    }
  });
}

function afterFaceBright(){
  const pid = faceSlots()[FED.cell], p = pid ? facePhoto(pid) : null;
  if(p) p.brightness = FED.bright;
  syncFaceKnobs(); renderFaceEditor(); renderFaceCell(FED.cell);
  saveFaceBright();
}

function saveFaceBright(){
  const pid = faceSlots()[FED.cell];
  saveBrightOf(pid ? facePhoto(pid) : null, FED.bright, el("face-saved"));
}

/* 촬영순 순서대로 자리를 다시 채운다(손으로 고친 것도 덮어쓴다) */
async function autoFace(){
  const btn = el("face-auto"); btn.disabled = true;
  const sid = SESSION.session_id;
  try{
    const r = await api("/api/face/auto", {method:"POST",
      headers:{"Content-Type":"application/json"},
      body: JSON.stringify({session_id: sid})});
    if(!applyState(sid, r)) return;
    drawFace();
    el("face-saved").textContent =
      `${r.placed}/${r.cells} 자리` + (r.placed ? ` · 자동 프레이밍 ${r.framed}장` : "");
  }catch(e){ el("face-saved").textContent = e.message; }
  finally{ btn.disabled = false; }
}

function bindFaceEditor(){
  const cv = el("face-canvas");
  const has = () => {
    const c = cellOf(FED.cell);
    return !!(c && !c.from && faceSlots()[FED.cell]);   // 파생 자리는 못 고친다
  };
  const knob = (id, set) => el(id).oninput = () => { if(has()){ set(); afterFaceEdit(); } };
  knob("fed-angle", () => FED.angle = +el("fed-angle").value);
  knob("fed-scale", () => FED.scale = +el("fed-scale").value / 100);
  knob("fed-tx",    () => FED.dx = +el("fed-tx").value);
  knob("fed-ty",    () => FED.dy = +el("fed-ty").value);
  el("fed-bright").oninput = () => {
    if(has()){ FED.bright = +el("fed-bright").value; afterFaceBright(); }
  };
  bindNum("fv-angle", -180, 180, .1, () => FED.angle, v => FED.angle = v,
          afterFaceEdit, syncFaceKnobs, has);
  bindNum("fv-scale", 50, 200, 1, () => FED.scale * 100, v => FED.scale = v / 100,
          afterFaceEdit, syncFaceKnobs, has);
  bindNum("fv-tx", -9999, 9999, 1, () => FED.dx, v => FED.dx = v,
          afterFaceEdit, syncFaceKnobs, has);
  bindNum("fv-ty", -9999, 9999, 1, () => FED.dy, v => FED.dy = v,
          afterFaceEdit, syncFaceKnobs, has);
  bindNum("fv-bright", -50, 50, 1, () => FED.bright, v => FED.bright = v,
          afterFaceBright, syncFaceKnobs, has);
  el("fed-reset-raw").onclick = () => {
    if(!has()) return;
    FED.dx = 0; FED.dy = 0; FED.scale = 1; FED.angle = 0;
    afterFaceEdit();
  };
  el("fed-reset").onclick = () => {
    if(!has()) return;
    const z = faceEditors0()[FED.cell] || {dx: 0, dy: 0, scale: 1, angle: 0};
    FED.dx = z.dx; FED.dy = z.dy; FED.scale = z.scale; FED.angle = z.angle;
    afterFaceEdit();
  };
  el("face-auto").onclick = autoFace;
  cv.addEventListener("pointerdown", e => {
    if(!has()) return;
    FED.drag = true; FED.lx = e.offsetX; FED.ly = e.offsetY; cv.setPointerCapture(e.pointerId);
  });
  cv.addEventListener("pointermove", e => {
    if(!FED.drag) return;
    const c = cellOf(FED.cell); if(!c) return;
    // CSS픽셀 → 캔버스픽셀 → 백엔드픽셀 순으로 되돌린다
    const f = cv.width / cv.clientWidth, k = cv.width / (c.w * facePpc());
    FED.dx += (e.offsetX - FED.lx) * f / k;
    FED.dy += (e.offsetY - FED.ly) * f / k;
    FED.lx = e.offsetX; FED.ly = e.offsetY;
    syncFaceKnobs(); renderFaceEditor(); renderFaceCell(FED.cell);
  });
  cv.addEventListener("pointerup", () => { if(FED.drag){ FED.drag = false; afterFaceEdit(); } });
  cv.addEventListener("wheel", e => {
    if(!has()) return;
    e.preventDefault();
    FED.scale = clamp(FED.scale * (e.deltaY < 0 ? 1.03 : .97), .5, 2);
    afterFaceEdit();
  }, {passive:false});
}

function drawMirrorNote(){
  const slots = faceSlots(), mirrors = faceMirrors();
  const note = el("face-mirror");
  if(!mirrors.length){ note.innerHTML = ""; note.hidden = true; return; }
  note.hidden = false;
  const mp = facePhoto(slots[mirrors[0].cell]);
  note.innerHTML = (mp ? `<img src="${mp.thumb}" alt="">` : `<span class="sw"></span>`) +
    `<span>슬라이드 ${mirrors.map(m => m.slide).join("·")}` +
    `${mirrors[0].label ? ` (${esc(mirrors[0].label)})` : ""}` +
    ` — <b>${esc(mirrorSourceName(mirrors[0]))}</b>에 연동됩니다. 그 자리의 사진과 구도를 고치면 여기도 같이 바뀝니다</span>`;
}

function drawPool(){
  const slots = faceSlots();
  const at = {};
  for(const c of faceCells()) if(slots[c.cell]) at[slots[c.cell]] = `${slideName(c)} ${posName(c.pos)}`;
  const ps = [...facePhotos(), ...otherPhotos()], pool = el("face-pool");
  pool.innerHTML = ps.length
    ? ps.map(p => {
        const used = at[p.id];
        return `<figure draggable="true" data-pid="${p.id}"${used ? ' class="used"' : ""}` +
               (used ? ` data-at="${esc(used)}"` : "") +
               ` title="${used ? esc(used) + "에 놓임 · 눌러서 옮기기" : "눌러서 켜진 자리에 넣기"}">` +
               `<img src="${p.card || p.thumb}" alt="" draggable="false" loading="lazy"></figure>`;
      }).join("")
    : `<p class="empty">얼굴 상자가 비어 있습니다</p>`;
  const cells = faceCells();
  const poolT = el("face-pool-t"); if(poolT) poolT.textContent = CASE.made ? "사진 " : "얼굴 사진";
  el("face-pool-n").textContent =
    ps.length ? `${cells.filter(c => slots[c.cell]).length}/${cells.length} 자리` : "";
  bindPoolDnD();
}

function drawFace(){
  if(!CASE || !CASE.enabled) return;
  ensureFocus();
  drawFaceSeg(); drawFaceBoard(); drawMirrorNote(); drawPool();
  // 환자정보 장이면 오른쪽을 칸 입력으로 바꾼다(사진 노브는 쓸 데가 없다)
  drawInfoDock();
  if(infoSlideOn() && !cellsOf(FSLIDE).length) return;
  if(FED.cell){ pickFace(FED.cell); return; }
  // 사진 자리가 없는 장(표지·계측선만 있는 장) — 편집기를 비워 둔다
  FED.img = null;
  el("face-dock-title").firstChild.textContent =
    `슬라이드 ${FSLIDE}${slideLabelOf(FSLIDE) ? " · " + slideLabelOf(FSLIDE) : ""}` +
    (linesOf(FSLIDE).length ? " · 사진 자리 없음(선만)" : " · 사진 자리 없음");
  setFaceKnobsEnabled(false);
  renderFaceEditor();
}

/* 파생 자리는 스스로 채우지 않으므로 되돌릴 실제 자리를 찾아 준다 */
function ownerCell(pid){
  const slots = faceSlots();
  return faceCells().map(c => c.cell).find(k => slots[k] === pid) || null;
}

function bindPoolDnD(){
  const pool = el("face-pool");
  pool.querySelectorAll("figure").forEach(f => {
    f.ondragstart = e => e.dataTransfer.setData("text/plain", f.dataset.pid);
    f.onclick = () => {
      const c = cellOf(FED.cell);
      if(c && !c.from) assignFace(FED.cell, f.dataset.pid);
    };
  });
  pool.ondragover  = e => { e.preventDefault(); pool.classList.add("over"); };
  pool.ondragleave = () => pool.classList.remove("over");
  pool.ondrop = e => {
    e.preventDefault(); pool.classList.remove("over");
    const pid = e.dataTransfer.getData("text/plain");
    const cell = pid && ownerCell(pid);
    if(cell) assignFace(cell, null);
  };
}

async function assignFace(cell, pid){
  const note = el("face-saved");
  note.textContent = "…";
  try{
    const r = await api("/api/face/assign", {method:"POST",
      headers:{"Content-Type":"application/json"},
      body: JSON.stringify({session_id: SESSION.session_id, cell, photo_id: pid})});
    if(REVIEW){
      REVIEW.face_slots = r.face_slots;
      REVIEW.face_editors = r.face_editors;
      REVIEW.face_editors0 = r.face_editors0;   // 새 사진에 다시 걸린 initial-fit
      REVIEW.face_framing = r.face_framing;
    }
    note.textContent = "저장됨";
    drawFace();
  }catch(e){ note.textContent = e.message; }
}

/* ══ 차수 노트 ═══════════════════════════════════════════════════════════════
   슬라이드의 텍스트 박스를 직접 타이핑하지 않는다. 칸을 채우면 서버가 서식에
   끼워 박스 텍스트를 만든다 — 차수마다 같은 모양으로 남게 하려는 것이다.
   비워 둔 칸이 만든 줄은 서버가 통째로 버린다("U: " 같은 껍데기를 안 남긴다). */
let NOTES = null;
const NOTE_DIRTY = new Map();   // 칸 -> 사람이 타이핑한 글. 저장은 이 칸들만 보낸다
const NOTE_LABEL = {NOTE_DATE:"좌상단 · 날짜/차수", NOTE_STATUS:"우상단 · 와이어/기간",
                    NOTE_SOAP:"좌상단 · s) p)", NOTE_LL:"좌하단 · 메모",
                    NOTE_NEXT:"우하단 · n) 다음"};

/* ── 줄 끝 날짜는 작게 ────────────────────────────────────────────────────────
   양식은 본문(예: 우상단 Tx./Rx.)이 15pt, 줄 끝 괄호에 붙는 날짜가 9pt 다.
   슬라이드에 적을 때도 같은 규칙으로 갈라 쓰므로(backend/case_deck.set_note_text),
   화면도 그대로 갈라 그려야 "보이는 대로 나온다"가 성립한다.
   판정 규칙은 서버의 _TAIL_PAREN 과 같다 — 본문이 있는 줄의 끝 괄호만, 괄호만
   있는 줄은 통째로 본문 크기.

   날짜 칸의 "(초진 A)" 는 날짜가 아니라 차수 표시라 줄이지 않는다 — 어느 박스가
   예외인지는 서버(notes.date_pt_except)가 정한다. */
const TAIL_PAREN = /\s*\([^()]*\)\s*$/;
function noteHtml(text, key){
  const skip = ((NOTES && NOTES.date_pt_except) || []).includes(key);
  const small = NOTES && NOTES.date_pt && !skip;
  return String(text == null ? "" : text).split("\n").map(ln => {
    if(small){
      const m = ln.match(TAIL_PAREN);
      if(m && ln.slice(0, m.index).trim())
        return esc(ln.slice(0, m.index)) + `<span class="sm">${esc(m[0])}</span>`;
    }
    return esc(ln);
  }).join("\n");
}

/* ── 십자뷰 판 위의 노트 오버레이 ────────────────────────────────────────────
   양식(template.pptx)의 텍스트박스 자리를 그대로 판 위에 얹어, 슬라이드에서
   보일 모습 그대로 고칠 수 있게 한다. 판은 슬라이드와 같은 4:3이고 자리는
   %로 환산되므로 판 크기가 바뀌어도 따라간다.

   값은 서식(notes.boxes)이 자동으로 채운다 — 경과 개월·초진 날짜까지. 여기서
   고치면 그 박스만 '통째로 고쳐 쓴 것'으로 서버에 남고 서식을 이긴다. */
/* 판의 비율을 **그 덱의 슬라이드**에 맞춘다.

   판 위에 겹쳐 그리는 것들(계측선·노트 상자)은 슬라이드 cm 좌표를 viewBox 로 쓰고
   판 상자에 늘려 맞춘다. 그래서 판이 4:3 로 굳어 있으면, 크기가 다른 덱에서는
   그 겹침이 통째로 어긋난 자리에 그려진다 — 결과물은 맞는데 화면이 거짓말을 한다.

   값이 없으면 CSS 의 4:3 으로 물러난다. */
function syncBoardShape(){
  if(!boardEl) return;
  const sl = NOTES && NOTES.slide;
  boardEl.style.aspectRatio = (sl && sl.w && sl.h) ? `${sl.w} / ${sl.h}` : "";
  if(sl && sl.h) boardEl.style.setProperty("--ar", sl.w / sl.h);
  if(boardEl.classList.contains("free") && CASE) drawArt(boardEl, CASE.main);     // 글에 들어갈 값이 도착했다
}

function drawNoteOverlay(){
  if(!boardEl) return;
  let layer = boardEl.querySelector(".noteov");
  if(!NOTES || !NOTES.layout || !NOTES.slide || !NOTES.slide.w){
    if(layer) layer.remove();
    return;
  }
  const sl = NOTES.slide;
  if(!layer){ layer = document.createElement("div"); layer.className = "noteov"; boardEl.appendChild(layer); }
  layer.innerHTML = "";
  drawPrevLines(layer);
  for(const key of noteOrder()){
    // 자유 기입 칸(②④⑤)은 판에 올리지 않는다 — 앱에서 적지 않기로 했다.
    // 그 상자들은 직전 차수 것을 물려받거나 빈 채로 두고 PowerPoint 에서 적는다.
    if(!(NOTES.preview || {}).hasOwnProperty(key)) continue;
    const r = NOTES.layout[key]; if(!r) continue;
    const box = document.createElement("div");
    box.className = "nbox" + ((NOTES.overrides || {})[key] ? " edited" : "");
    box.style.left   = `${r.x / sl.w * 100}%`;
    box.style.top    = `${r.y / sl.h * 100}%`;
    box.style.width  = `${r.w / sl.w * 100}%`;
    box.style.height = `${r.h / sl.h * 100}%`;
    const ta = document.createElement("textarea");
    ta.value = (NOTES.preview || {})[key] || "";
    ta.spellcheck = false;
    ta.title = NOTE_LABEL[key] || key;
    // 글꼴을 양식에서 읽은 값으로 맞춘다. pt는 슬라이드 폭 기준이므로 판 크기에
    // 비례해야 하는데, 여기서 px로 굳히면 안 된다 — 판이 숨겨져 있을 때(탭 전환
    // 전) clientWidth 가 0이라 엉뚱한 크기로 박히고, 다시 그릴 때마다 값이 널뛴다.
    // 크기는 CSS(100cqw 기준)에 맡기고 여기서는 pt 숫자만 넘긴다.
    const f = r.font || {};
    if(f.size_pt) box.style.setProperty("--nt-pt", f.size_pt);
    if(NOTES.date_pt) box.style.setProperty("--nt-sm", NOTES.date_pt);
    if(f.color) box.style.setProperty("--nt-ink", `#${f.color}`);
    if(f.bold) box.style.setProperty("--nt-w", "700");
    // 한 상자 안에서 15pt 본문과 9pt 날짜를 함께 보이려면 textarea 로는 안 된다
    // (글자 크기가 상자마다 하나뿐이다). 그래서 같은 자리에 그린 미리보기를
    // 겹쳐 두고, 고치는 동안(포커스)에만 textarea 를 드러낸다.
    const pv = document.createElement("div");
    pv.className = "nprev";
    pv.innerHTML = noteHtml(ta.value, key);
    ta.oninput = () => {
      box.classList.add("edited");
      pv.innerHTML = noteHtml(ta.value, key);
      queueNoteBox(key, ta.value);
    };
    ta.onfocus = () => { box.classList.add("editing"); showNoteDock(key); };
    ta.onblur = () => box.classList.remove("editing");
    box.appendChild(pv);
    box.appendChild(ta);
    // 번호표 — 사람이 "3번 박스"라고 부를 수 있게. 순서는 서버가 정한다.
    const badge = document.createElement("span");
    badge.className = "nnum"; badge.textContent = noteNo(key);
    badge.title = NOTE_LABEL[key] || key;
    badge.onclick = () => showNoteDock(key);
    box.appendChild(badge);
    // 서식으로 되돌리기 — 자동 계산값을 다시 쓰고 싶을 때
    const rst = document.createElement("button");
    rst.type = "button"; rst.className = "nrst"; rst.textContent = "↺";
    rst.title = "서식(자동 계산)으로 되돌리기";
    rst.onclick = async () => { await flushSaves(); await saveNoteBoxes({[key]: ""}); drawNoteOverlay(); };
    box.appendChild(rst);
    layer.appendChild(box);
  }
}

/* 직전 차수 슬라이드에 그려져 있던 선 — 확정하면 그 자리로 따라온다.
   검수 중에 어디로 갈지 보이지 않으면 사진을 맞춘 뒤에야 알게 된다.
   보여주기만 한다: 자리를 옮기는 것은 PowerPoint 에서 할 일이다. */
function drawPrevLines(layer){
  const list = (NOTES && NOTES.prev_lines) || [];
  if(!list.length) return;
  const sl = NOTES.slide;
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "prevlines");
  svg.setAttribute("viewBox", `0 0 ${sl.w} ${sl.h}`);
  svg.setAttribute("preserveAspectRatio", "none");
  for(const ln of list){
    const e = document.createElementNS(NS, "line");
    e.setAttribute("x1", ln.x1); e.setAttribute("y1", ln.y1);
    e.setAttribute("x2", ln.x2); e.setAttribute("y2", ln.y2);
    // 원본 굵기를 따르되 너무 가늘면 안 보인다 — 최소 굵기를 둔다
    if(ln.width_pt)
      e.setAttribute("stroke-width",
                     Math.max(0.08, ln.width_pt * sl.w / 720).toFixed(3));
    const t = document.createElementNS(NS, "title");
    t.textContent = `${ln.name} — 직전 차수 슬라이드의 선. 확정하면 이 자리로 들어갑니다`;
    e.appendChild(t);
    svg.appendChild(e);
  }
  layer.appendChild(svg);
}

const noteOrder = () => (NOTES && NOTES.order) || [];
const noteNo = key => noteOrder().indexOf(key) + 1;

/* dock 을 사진 편집기 ↔ 노트 편집기로 바꾼다.
   노트 박스를 만지는 동안 오른쪽에 사진 노브가 떠 있어 봐야 쓸 데가 없다.

   ★ 예전에는 여기서 서식({칸이름} 이 든 문자열)을 직접 고치게 했는데, 그 문법을
   읽어야 값을 넣을 수 있어서 쓰기가 어려웠다. 지금은 **그 박스를 채우는 칸만**
   보통 입력칸으로 띄운다 — 서식은 config 가 들고 있고 사람은 값만 채운다. */
let NOTE_FOCUS = null;

function showNoteDock(key){
  const photo = el("dock-photo"), note = el("dock-note");
  if(!photo || !note) return;
  NOTE_FOCUS = key;
  photo.hidden = true; note.hidden = false;
  el("dock-title").firstChild.textContent = `${noteNo(key)}. ${NOTE_LABEL[key] || key}`;
  drawNoteDock(key);
}

function showPhotoDock(){
  const photo = el("dock-photo"), note = el("dock-note");
  if(!photo || !note) return;
  NOTE_FOCUS = null;
  photo.hidden = false; note.hidden = true;
}

/* 고른 박스를 채우는 칸만 세로로 늘어놓는다. 칸을 고치면 그 박스의 글이 서식에
   따라 다시 만들어지고, 판 위 글자도 곧바로 바뀐다. */
function drawNoteDock(key){
  const box = el("nt-fields"), sub = el("nt-sub");
  if(!box || !NOTES) return;
  const keys = ((NOTES.box_fields || {})[key]) || [];
  const byKey = k => (NOTES.fields || []).find(f => f.key === k);
  const overridden = !!(NOTES.overrides || {})[key];

  sub.textContent = keys.length
    ? "이 칸들이 왼쪽 박스를 채웁니다"
    : "이 박스는 채울 칸이 없습니다 — 판 위에서 직접 고쳐 쓰세요";
  box.innerHTML = "";
  for(const k of keys){
    const f = byKey(k); if(!f) continue;
    // 병원번호 칸은 폴더명에서 못 읽은 환자에게만 보인다 — 있는 값을 또 묻지 않는다
    if(f.key === "hospital_id" && SESSION && SESSION.ids && SESSION.ids.hospital_id)
      continue;
    box.appendChild(noteFieldRow(f));
  }
  // 직접 고쳐 쓴 박스는 칸을 바꿔도 글이 안 바뀐다 — 그 사실을 알리고 되돌릴 길을 준다
  const rst = el("nt-reset");
  rst.hidden = !overridden;
  rst.onclick = async () => {
    await flushSaves();                    // 막 친 글이 되돌린 뒤에 도착해 다시 덮지 않게
    await saveNoteBoxes({[key]: ""});
    drawNoteOverlay(); drawNoteDock(key);
  };
  if(overridden)
    sub.textContent = "이 박스는 판 위에서 직접 고쳐 썼습니다 — 칸을 바꿔도 그대로입니다";
}

/* 칸 하나. 노트 dock 과 환자정보 dock 이 같은 모양을 쓴다. */
function noteFieldRow(f){
  const lab = document.createElement("label");
  lab.textContent = f.label;
  const v = (NOTES.values || {})[f.key] || "";
  const input = (f.lines || 1) > 1
    ? document.createElement("textarea") : document.createElement("input");
  if((f.lines || 1) > 1) input.rows = f.lines; else input.type = "text";
  input.value = v;
  input.placeholder = f.hint || "";
  input.spellcheck = false;
  // 사람이 실제로 타이핑한 칸만 표시한다 — 저장할 때 이 칸들만 보낸다.
  // 예전에는 모든 칸을 통째로 보냈고, 서버가 전부를 "사용자 수정"으로 기록해
  // 기본값이 얼어붙었다: 기준일을 바꿔도 이미 굳은 옛 값이 이겨서 노트가 안 변했다.
  input.oninput = () => {
    NOTE_DIRTY.set(f.key, input.value);
    NOTES.values[f.key] = input.value; queueNoteValues();
  };
  lab.appendChild(input);

  // 기간 칸(Tx/Rx/App)에는 기준일 선택과 "이전 값 그대로"를 붙인다.
  // 실측 기록을 보면 기준일은 여러 번 바뀌고(재진단·단계 전환), 어떤 기간은
  // 여러 차수에 걸쳐 값이 멈춰 있다(장치 제거 후). 둘 다 사람이 정한다.
  const PERIOD = {tx_period: "tx", rx_period: "rx", app_period: "app"};
  const pk = PERIOD[f.key];
  if(pk){
    const st = (NOTES.periods || {})[pk] || {dates: [], today: ""};
    // 상태는 넷뿐이다 — 자동(기존 기준일) · 이번 차수부터 · 이전 값 그대로 · 안 씀.
    // 날짜 체크박스 나열은 상태가 몇 개인지 안 보여서 세그먼트 버튼으로 바꿨다.
    const mode = st.keep ? "keep"
               : st.start === "none" ? "none"
               : (st.start && st.start === st.today) ? "reset" : "auto";
    const wrap = document.createElement("div");
    wrap.className = "hint pseg-wrap";

    // 저장 뒤 노트를 다시 받아 판 위 글과 dock 을 새로 그린다
    const send = (patch) => api("/api/notes", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({session_id: SESSION.session_id,
                              period: {[pk]: patch}})})
      .then(async () => {
        await loadNotes();
        if(NOTE_FOCUS) drawNoteDock(NOTE_FOCUS);
      }).catch(() => {});

    const seg = document.createElement("div");
    seg.className = "seg pseg";
    const MODES = [
      ["auto", "자동", "기존 기준일에서 개월이 계속 늘어납니다",
       () => send({start: "", keep: false})],
      ["reset", "이번 차수부터", "기준일을 이번 촬영일로 새로 시작합니다",
       () => send({start: st.today, keep: false})],
      ["keep", "이전 값 그대로", "개월을 다시 세지 않고 직전 차수 줄을 그대로 씁니다",
       () => send({keep: true})],
      ["none", "안 씀", "날짜 없이 기간만 적습니다",
       () => send({start: "none", keep: false})],
    ];
    for(const [m, nm, tip, act] of MODES){
      if(m === "keep" && !st.last) continue;    // 직전 값이 없으면 의미가 없다
      if(m === "reset" && !st.today) continue;
      const b = document.createElement("button");
      b.type = "button"; b.textContent = nm; b.title = tip;
      b.setAttribute("aria-pressed", m === mode);
      b.onclick = act;
      seg.appendChild(b);
    }
    wrap.appendChild(seg);

    // 자동 모드에서는 **기준일을 늘 보여주고 고칠 수 있게** 한다.
    // 예전에는 이력이 둘 이상일 때만 고르는 상자를 냈다 — 이력에 없는 날짜를
    // 넣을 길이 없었고, 하나뿐인 기간은 무엇을 기준으로 세는지도 안 보였다.
    if(mode === "auto"){
      // 후보는 덱에서 읽은 차수 날짜 전부 + 기간 줄에 적혀 있던 기준일 + 이번 차수.
      // 기준일은 대개 "어느 차수부터" 라서 차수 글자를 함께 보인다.
      // 목록은 드롭다운으로 낸다 — datalist 는 브라우저마다 안 펼쳐진다.
      const cur = st.start || (st.dates || [])[0] || "";
      const opts = st.options || (st.dates || []).map(d => ({date: d, visit: ""}));
      const cap = document.createElement("span");
      cap.className = "pdate-cap";
      cap.textContent = "기준일";
      const sel = document.createElement("select");
      sel.className = "pdate";
      const seen = new Set();
      for(const o of opts){
        if(seen.has(o.date)) continue;
        seen.add(o.date);
        const op = document.createElement("option");
        op.value = o.date;
        op.textContent = o.visit ? `${o.date} · ${vn(o.visit)}` : o.date;
        sel.appendChild(op);
      }
      if(cur && !seen.has(cur)){            // 목록에 없는 값도 잃지 않는다
        const op = document.createElement("option");
        op.value = cur; op.textContent = cur;
        sel.insertBefore(op, sel.firstChild);
      }
      sel.value = cur;
      sel.onchange = () => send({start: sel.value, keep: false});
      wrap.appendChild(cap);
      wrap.appendChild(sel);
    }
    lab.appendChild(wrap);
  }
  return lab;
}

// 타이핑 중에 오버레이를 다시 그리면 커서가 튄다 — 저장만 한다
function queueNoteBox(key, val){ queueSave("notebox:" + key, 400, () => saveNoteBoxes({[key]: val})); }

/* 서버로 보낸다. payload 를 안 주면 칸 값 전체를 보낸다.

   ★ 여기는 반드시 **한 개**여야 한다. 예전에는 같은 이름의 함수가 아래쪽에 하나
   더 있어서 나중 선언이 이걸 통째로 덮었고, 그쪽은 인자를 무시하고 values 만
   보냈다 — 판 위 오버레이에서 고쳐 쓴 박스(boxes)가 서버에 닿지도 못하고
   버려져, 확정해도 PPT 에 남지 않았다. */
async function saveNotes(payload){
  if(!SESSION) return;
  const marks = [el("ed-saved"), el("face-saved")].filter(Boolean);
  for(const m of marks) m.textContent = "…";
  try{
    const sid = SESSION.session_id;
    const got = await api("/api/notes", {method:"POST",
      headers:{"Content-Type":"application/json"},
      body: JSON.stringify({session_id: sid,
                            // 타이핑한 칸만 — 전체를 보내면 서버가 모든 칸을
                            // "사용자 수정"으로 얼려 자동 계산이 다시는 안 바뀐다
                            ...(payload || {values: Object.fromEntries(NOTE_DIRTY)})})});
    if(!SESSION || SESSION.session_id !== sid) return;
    NOTES = got;
    Object.assign(NOTES.values, Object.fromEntries(NOTE_DIRTY));   // 기다리는 사이 더 친 글을 옛 값이 덮지 않게
    for(const m of marks) m.textContent = "저장됨";
  }catch(e){
    for(const m of marks) m.textContent = "저장 실패";
  }
}

const saveNoteBoxes = boxes => saveNotes({boxes});

async function loadNotes(){
  // 노트는 **덱에 적는 글**이다. fast 모드는 덱을 만들지 않으므로 받을 것이 없고,
  // 환자 없이 여는 세션은 환자 정보 자체가 없어 서버가 만들 수도 없다.
  // 부르는 자리가 여럿이라(사진을 넣고 뺄 때마다) 여기 한 곳에서 막는다.
  if(FAST) return;
  if(!SESSION) return;
  try{
    NOTES = await api(`/api/notes/${SESSION.session_id}`);
    syncBoardShape();             // 슬라이드 크기는 여기서 처음 온다 — 판을 먼저 맞춘다
    drawNoteOverlay();
    drawInfoDock();               // 환자정보 장을 보고 있으면 칸도 채워 준다
  }catch(e){ /* 판 위 오버레이가 안 뜰 뿐, 다른 작업은 계속할 수 있다 */ }
}

/* 칸을 타이핑하는 동안 매 글자마다 보내지 않는다. 저장이 끝나면 판 위
   오버레이도 다시 그린다 — 서식이 만든 글이 곧바로 보여야 한다. */
function queueNoteValues(){
  queueSave("notevals", 250, async () => {
    await saveNotes();
    drawNoteOverlay();
    drawInfoBoxes();              // 환자정보 장의 미리보기도 같이 따라간다
  });
}

/* 검수·조정 화면의 탭. IntraOral은 십자뷰 편집, FACE는 케이스 슬라이드 배치.
   FACE는 케이스 덱을 만드는 초진에서만 열린다 — 재진은 십자뷰만 이어붙인다. */
let TAB = "io";
function faceTabOpen(){
  // fast 모드는 덱을 만들지 않는다 — 얼굴을 놓을 슬라이드 자리 자체가 없다.
  if(FAST) return false;
  return !!(CASE && CASE.enabled && SESSION && (SESSION.mode === "first" || CASE.made));
}
/* 사람이 직접 넣는 칸(방사선 사진 등). 얼굴과 달리 어느 사진이든 넣을 수 있다 */
const isManualTag = c => isManual(c.cell) || (!!c.from && isManual(c.from));
const isManual = k => !!(CASE && (CASE.manual || []).includes(k));
const extraTabOpen = () => extraOf().length > 0;
/* 추가 작업용 — 구내 판(pane io)을 그대로 쓰되 판 대신 캔버스가 자리를 차지하고,
   선택기에는 사진마다 칸이 하나씩 붙는다(Fastest Lap 의 얼굴과 같은 구조). */
function drawExtraSeg(){
  segEl.innerHTML = "";
  extraOf().forEach((pid, i) => {
    const g = document.createElement("button");
    g.textContent = `추가 ${i + 1}`; g.dataset.key = EXTRA_KEY + pid;
    g.onclick = () => pick(g.dataset.key);
    segEl.appendChild(g);
  });
}
function showTab(name){
  if(name === "face" && !faceTabOpen()) name = "io";
  if(name === "extra" && !extraTabOpen()) name = "io";
  TAB = name;
  document.querySelectorAll("#proc-tabs button").forEach(b =>
    b.setAttribute("aria-selected", String(b.dataset.tab === name)));
  document.querySelectorAll('.view[data-view="proc"] .pane').forEach(p =>
    p.classList.toggle("on", p.dataset.pane === (name === "extra" ? "io" : name)));
  // 헤더 선택기: 슬롯은 십자뷰, 슬라이드는 FACE, 추가 작업용은 사진마다
  segEl.hidden = name === "face";
  const fseg = el("face-seg"); if(fseg) fseg.hidden = name !== "face";
  const ovb = el("ov-bar"), kh = document.querySelector("#dock-photo .keyhint");
  if(name === "extra"){
    drawExtraSeg();
    if(ovb) ovb.hidden = true;
    if(kh) kh.hidden = false;          // Space · Shift 는 여기서도 쓴다 (Tab · 1–5 는 뜻이 없어 CSS 로 접는다)
    document.body.classList.add("tab-extra");
    const first = EXTRA_KEY + extraOf()[0];
    pick(isExtraKey(ED.slot) && primaryOf(ED.slot) ? ED.slot : first);
    return;
  }
  if(kh) kh.hidden = false;
  document.body.classList.remove("tab-extra");
  // FACE 탭으로 가면 판 자리가 그쪽 것이 된다 — 캔버스를 먼저 제자리로 돌린다
  if(name !== "io") exitZoom();
  if(name === "io" && isExtraKey(ED.slot)){
    // 추가 작업용에서 돌아왔다 — 크게 보기를 접고 선택기와 판을 슬롯 것으로 되돌린다
    ZOOM.face = false; exitZoom();
    ED.slot = null;
    drawBoard();
    drawNoteOverlay(); drawPeekBadge();
    return;
  }
  // 숨어 있던 판은 그 사이 격자를 못 그렸다(숨은 캔버스는 크기를 모른다).
  // 탭이 열리는 지금 다시 그린다 — 안 그러면 격자가 얇게 박힌 채로 보인다.
  if(name === "io"){ if(ED.slot) renderEditor(); redrawBoardSlots(); }
  if(name === "face") drawFace();
  // 판이 다시 보이면 노트 오버레이도 다시 얹는다 — 탭을 오가도 사라지지 않게.
  if(name === "io") drawNoteOverlay();
  drawPeekBadge();   // 대보기 칩은 머리글에 있다 — 판이 없는 탭에서는 거둔다
}
function syncTabs(){
  const gate = (name, open, tip) => {
    const b = document.querySelector(`#proc-tabs button[data-tab="${name}"]`);
    if(b){ b.disabled = !open; b.title = tip; }
  };
  gate("face", faceTabOpen(),
       faceTabOpen() ? "케이스 슬라이드에 얼굴 사진 배치"
                     : "초진에서 케이스 덱을 만들 때만 쓸 수 있습니다");
  gate("extra", extraTabOpen(),
       extraTabOpen() ? "슬라이드에 넣지 않고 조정해서 파일로만 저장하는 사진"
                      : "자동 분류에서 추가 작업용 상자에 사진을 넣으면 열립니다");
  const xn = el("extra-n"); if(xn) xn.textContent = extraOf().length || "";
  // 노트는 세션이 열리자마자 받아 둔다 — 자동분류를 마치고 검수·조정에 들어온
  // 순간부터 십자뷰 판 위에 텍스트 박스가 얹혀 있어야 하기 때문이다.
  // fast 모드는 덱을 안 만드니 적을 곳이 없다 — 받지 않는다.
  if(SESSION && !NOTES && !FAST) loadNotes();
  showTab(TAB);   // 못 여는 탭이면 showTab이 알아서 io로 돌린다
}

document.querySelectorAll("#proc-tabs button").forEach(b =>
  b.onclick = () => showTab(b.dataset.tab));

function showView(v){
  VIEW = v;
  document.querySelectorAll(".view").forEach(x => x.classList.toggle("on", x.dataset.view === v));
  document.querySelectorAll(".nav").forEach(n =>
    n.dataset.view === v ? n.setAttribute("aria-current","page") : n.removeAttribute("aria-current"));
  renderVisitBadges();
}

function setTheme(t){
  document.documentElement.dataset.theme = t;
  try{ localStorage.setItem("crocs-theme", t); }catch(e){}
  syncThemeSeg();
}

el("btn-new-pt").onclick = openNewDialog;
{ const kb = el("btn-keys"), kd = el("dlg-keys");
  if(kb && kd){ kb.onclick = () => kd.showModal(); el("keys-close").onclick = () => kd.close(); } }
el("new-cancel").onclick = () => dlg().close();
el("new-ok").onclick = async () => { if(await okToDrop("새 환자로 넘어갈까요?", "넘어가기")) openSession(newIds(), "new-err"); };
for(const id of ["f-name","f-ortho"]){
  el(id).oninput = syncPreview;
  el(id).onkeydown = e => { if(e.key === "Enter"){ e.preventDefault(); el("new-ok").click(); } };
}
/* 위치를 옮긴 뒤 화면을 그 위치의 것으로 갈아 끼운다.

   설정 창을 닫는 것까지가 한 동작이다 — 위치를 골랐는데 창이 그대로 떠 있으면
   목록이 그 뒤에 가려져, 갱신이 됐는데도 "안 뜬다"로 보인다.
   검색어도 비운다. 앞 위치에서 치던 이름이 남아 있으면 새 위치의 환자가
   전부 걸러져 빈 목록이 된다. */
async function showRoot(root, roots){
  if(HEALTH) HEALTH.root = root;
  drawRoots(roots, root);
  el("dlg-set").close();
  resetSession();
  el("find").value = "";
  await loadPatients();
  drawDetail();
  loadMaint();
}

/* 고른 위치로 갈아탄다. 담아둔 사진은 옛 위치의 임시 폴더에 있으므로 함께 버린다. */
async function selectRoot(path){
  const now = (ROOTS.find(r => r.current) || {}).path || "";
  if(!path || path === now) return;
  if(!await okToDrop("저장 위치를 바꿀까요?", "바꾸기")){
    drawRoots();                       // 고른 것을 되돌린다
    return;
  }
  try{
    const r = await api("/api/root/select", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({path})});
    await showRoot(r.root, r.roots);
  }catch(e){
    uiAlert("그 위치로 바꾸지 못했습니다\n" + (e.message || e));
    drawRoots();
  }
}
for(const id of ["root-sel", "set-root-sel"])
  el(id).onchange = e => selectRoot(e.target.value);

/* 목록에서만 뺀다 — 폴더와 그 안의 환자 자료는 건드리지 않는다. */
el("set-forget").onclick = async () => {
  const path = el("set-root-sel").value;
  if(!path) return;
  if(!await uiConfirm("저장 위치를 목록에서 뺍니다\n폴더와 그 안의 자료는 그대로 남습니다.\n" + path, {ok: "빼기"}))
    return;
  try{
    const r = await api("/api/root/forget", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({path})});
    drawRoots(r.roots);
  }catch(e){ uiAlert(String(e.message || e)); }
};

/* 저장 위치 더하기 — 폴더를 고르고, 고른 그 위치로 바로 옮겨 간다.
   툴바의 ＋ 도 설정 창을 거치지 않고 여기로 온다. 위치를 더하려는 사람에게
   설정 창은 한 번 더 눌러야 하는 문일 뿐이다. */
async function addRoot(){
  const got = await pickFolder(HEALTH && HEALTH.root);
  if(got === null) return;
  if(got === undefined){                 // 네이티브 창을 못 띄우면 앱 안 폴더 트리로
    openSettings();
    const host = el("set-picker"); host.hidden = false; drawRootPicker("", host);
    return;
  }
  if(!await okToDrop("저장 위치를 바꿀까요?", "바꾸기")) return;
  try{
    const r = await api("/api/root", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({path: got})});
    await showRoot(r.root, r.roots);
  }catch(e){ uiAlert("그 위치를 쓸 수 없습니다\n" + (e.message || e)); }
}
el("btn-root").onclick = addRoot;
el("btn-set").onclick = openSettings;
/* 업데이트 확인 — 예전에는 켤 때 딱 한 번만 봤다. 켜 둔 채로 며칠 쓰는 사람은
   새 버전이 나온 걸 알 길이 없어서, 확인하려고 프로그램을 다시 켜야 했다. */
el("btn-upd-check").onclick = async () => {
  const b = el("btn-upd-check"), l = b.querySelector(".lbl") || b, t = l.textContent;
  b.disabled = true; l.textContent = "확인 중…";
  try{ await checkUpdate(true); }
  finally{ b.disabled = false; l.textContent = t; }
};
// 피드백 — 구글 폼을 새 탭으로. 앱 상태와 무관하니 언제든 눌러도 안전하다.
el("btn-fb").onclick = () =>
  window.open("https://forms.gle/k8MRUas5LwGAxFnB9", "_blank", "noopener");

/* ── 폴더 이름 형식 — 블록 조립 ──────────────────────────────────────────────
   [이름]·[병록번호]·[교정번호] 필드 블록과 구분자(-, _, .) 블록을 **끌어서**
   원하는 자리에 놓아 형식을 만든다. 아래에 실제 폴더들이 이 형식으로 읽히는지
   실시간으로 보인다. */
const PAT = {toks: [], saved: [], timer: null, kind: "folder", def: ""};
const patKey = () => PAT.kind === "ppt" ? "ppt_patterns" : "folder_patterns";
const patNoun = () => PAT.kind === "ppt" ? "PPT" : "폴더";

const patRecog = (pat) => /\{(seq|any|all|[dc]\d+-\d+)\}/.test(pat);  // 인식 전용 형식인가
const RECOG_LABEL = v => v === "seq" ? "순번"
  : v === "any" ? "*아무거나"
  : v === "all" ? "**전부(구분자 포함)"
  : (v[0] === "d" ? "숫자" : "문자") + v.slice(1).replace("-", "~");

/* 생성 시 실제로 쓰일 모습 — 백엔드 strip_recognition 과 같은 규칙.
   인식 전용 블록을 빼고, 빈 자리 양옆에 겹친 같은 구분자는 하나로 접는다. */
function patStrip(pat){
  const parts = pat.split(/(\{[^}]+\})/);
  const out = [];
  let dropped = false;
  for(let part of parts){
    if(!part) continue;
    const m = part.match(/^\{([^}]+)\}$/);
    if(m && /^(seq|any|all|[dc]\d+-\d+)$/.test(m[1])){ dropped = true; continue; }
    if(dropped && !m && out.length){
      const prev = out[out.length - 1];
      while(part && "-_. ".includes(part[0]) && prev.endsWith(part[0]))
        part = part.slice(1);
    }
    dropped = false;
    if(part) out.push(part);
  }
  return out.join("").replace(/^[-_. ]+|[-_. ]+$/g, "");
}
const patExample = (pat) => pat
  .replace(/\{seq\}/g, "3")
  .replace(/\{any\}/g, "…").replace(/\{all\}/g, "…").replace(/\{d\d+-\d+\}/g, "12")
  .replace(/\{c\d+-\d+\}/g, "ab")
  .replace("{name}", "홍길동")
  .replace("{hospital_id}", idRule("hospital").sample || "111111111")
  .replace("{ortho_id}", idRule().sample);

async function patPost(list){
  el("pat-msg").textContent = "…";
  try{
    const p = await api("/api/prefs", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({[patKey()]: list})});
    PAT.saved = p[patKey()] || [];
    el("pat-msg").textContent = "저장됐습니다";
    patRenderSaved(); patCheck();
    if(typeof loadPatients === "function") loadPatients();
  }catch(e){ el("pat-msg").textContent = e.message; }
}

function patRenderSaved(){
  const box = el("pat-saved"); if(!box) return;
  box.innerHTML = "";
  // 등록한 목록이 전부다 — 기본 형식은 목록이 비어 있을 때만 안전망으로
  // 나타난다(— 기본 표시). 형식을 하나라도 등록하면 기본은 어디에도 안 낀다.
  const def = PAT.def || "{name}_{hospital_id}_{ortho_id}";
  const implicit = !PAT.saved.length;
  const rows = implicit ? [def] : PAT.saved.slice();
  rows.forEach((pat, i) => {
    const r = document.createElement("div");
    const star = document.createElement("span");
    star.textContent = i === 0 ? "★" : "";
    const ex = document.createElement("span");
    ex.className = "ex";
    // 인식 전용 블록(순번 등)은 생성 때 없는 셈 친다 — ★ 형식이면 실제로
    // 만들어질 모습을 함께 보여준다.
    ex.textContent = patExample(pat)
      + (i === 0 && patRecog(pat) ? ` → 생성 시 ${patExample(patStrip(pat))}` : "")
      + (implicit ? " — 기본" : "");
    ex.title = pat;
    const up = document.createElement("button");
    up.textContent = "▲";
    up.title = `이 형식으로 새 ${patNoun()} 생성` +
      (patRecog(pat) ? " (인식 전용 블록은 빼고 만듭니다)" : "");
    up.onclick = () => patPost([pat, ...PAT.saved.filter(p => p !== pat)]);
    const bx = document.createElement("button");
    bx.textContent = "×";
    bx.onclick = () => patPost(PAT.saved.filter(p => p !== pat));
    r.append(star, ex, up, bx);
    box.appendChild(r);
  });
}
const PAT_FIELDS = {name: "이름", get hospital_id(){ return idRule("hospital").name; }, get ortho_id(){ return idRule().name; }};
const lenOf = r => r.min === r.max ? r.min : `${r.min}~${r.max}`;
const patFields = () => PAT_FIELDS;

function patTokens(pattern){
  const out = [];
  const re = /\{(name|hospital_id|ortho_id)\}|\{(seq|any|all|[dc]\d+-\d+)\}|([^{]+)/g;
  let m;
  while((m = re.exec(pattern))){
    if(m[1]) out.push({t: "f", k: m[1]});
    else if(m[2]) out.push({t: "r", v: m[2]});   // 인식 전용
    else out.push({t: "s", v: m[3]});
  }
  return out;
}
const patString = () =>
  PAT.toks.map(t => t.t === "f" || t.t === "r" ? `{${t.k || t.v}}` : t.v).join("");

/* from 번째 블록을 빼서 to 자리(빼기 전 인덱스 기준)에 끼워 넣는다 */
function patMove(from, to){
  if(from == null || from === to) return;
  if(from < to) to--;                    // 빼낸 만큼 뒤쪽 자리가 당겨진다
  const [tok] = PAT.toks.splice(from, 1);
  PAT.toks.splice(to, 0, tok);
  PAT.drag = null;
  patRender();
}

function patRender(){
  const row = el("pat-row"); if(!row) return;
  row.innerHTML = "";
  PAT.toks.forEach((t, i) => {
    const c = document.createElement("span");
    c.className = "patchip" + (t.t === "s" ? " sep" : "");
    const label = t.t === "f"
      ? (PAT_FIELDS[t.k] || t.k)
        + (t.k === "name" ? "" : `(${lenOf(idRule(t.k === "ortho_id" ? "ortho" : "hospital"))})`)
      : t.t === "r" ? RECOG_LABEL(t.v)
      : t.v === " " ? "␣" : t.v;
    // 잡아서 원하는 자리에 놓는다 — 마우스 위치가 칩의 왼/오른쪽 절반이냐로
    // 앞에 끼울지 뒤에 끼울지 정한다.
    c.draggable = true;
    c.title = "끌어서 자리를 옮깁니다";
    c.addEventListener("dragstart", e => {
      PAT.drag = i;
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", String(i));  // Firefox 요구사항
      requestAnimationFrame(() => c.classList.add("drag"));
    });
    c.addEventListener("dragend", () => {
      PAT.drag = null;
      row.querySelectorAll(".patchip").forEach(x =>
        x.classList.remove("drag", "ins-l", "ins-r"));
    });
    c.addEventListener("dragover", e => {
      if(PAT.drag == null) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      const before = e.offsetX < c.offsetWidth / 2;
      c.classList.toggle("ins-l", before);
      c.classList.toggle("ins-r", !before);
    });
    c.addEventListener("dragleave", () => c.classList.remove("ins-l", "ins-r"));
    c.addEventListener("drop", e => {
      e.preventDefault();
      e.stopPropagation();                // row 의 "맨 뒤로" 처리와 겹치지 않게
      const before = e.offsetX < c.offsetWidth / 2;
      patMove(PAT.drag, i + (before ? 0 : 1));
    });
    const bx = document.createElement("button"); bx.textContent = "×";
    bx.onclick = () => { PAT.toks.splice(i, 1); patRender(); };
    c.append(document.createTextNode(label), bx);
    row.appendChild(c);
  });
  // 칩 밖(줄의 빈 자리)에 놓으면 맨 뒤로 간다
  row.ondragover = e => { if(PAT.drag != null) e.preventDefault(); };
  row.ondrop = e => { e.preventDefault(); patMove(PAT.drag, PAT.toks.length); };
  const ex = el("pat-ex");
  const tail = PAT.kind === "ppt" ? ".pptx" : "";   // 확장자는 저장할 때 붙는다
  const ps = patString();
  ex.textContent = !ps ? "—"
    : patExample(ps) + tail + (patRecog(ps)
        ? `  →  생성 시 ${patExample(patStrip(ps))}${tail}` : "");
  clearTimeout(PAT.timer);
  PAT.timer = setTimeout(patCheck, 300);
}

async function patCheck(){
  const box = el("pat-list"); if(!box) return;
  box.hidden = false;
  try{
    const d = await api("/api/pattern_check?kind=" + PAT.kind + "&pattern=" +
                        encodeURIComponent(patString()));
    box.innerHTML = "";
    for(const it of d.items){
      const r = document.createElement("div");
      const mark = it.match ? ["✓", "ok"] : it.fallback ? ["↩", "old"] : ["✗", "no"];
      r.innerHTML = `<span class="${mark[1]}">${mark[0]}</span>`;
      r.appendChild(document.createTextNode(it.name));
      box.appendChild(r);
    }
    if(!d.items.length)
      box.textContent = PAT.kind === "ppt" ? "PPT 파일이 아직 없습니다"
                                           : "폴더가 아직 없습니다";
  }catch(e){ box.textContent = "목록을 읽지 못했습니다"; }
}

async function patLoad(){
  try{
    const p = await api("/api/prefs");
    PAT.saved = p[patKey()] || [];
    PAT.def = (PAT.kind === "ppt" ? p.ppt_pattern_default
               : p.folder_pattern_default)
              || "{name}_{hospital_id}_{ortho_id}";
    PAT.toks = patTokens((PAT.saved[0] || PAT.def).replace(/\.pptx$/i, ""));
  }catch(e){ PAT.saved = []; PAT.toks = patTokens("{name}_{hospital_id}_{ortho_id}"); }
  const kb = el("pat-kind");
  if(kb) for(const b of kb.children){
    b.setAttribute("aria-pressed", b.dataset.k === PAT.kind);
    b.onclick = () => { PAT.kind = b.dataset.k; patLoad(); };
  }
  const desc = el("pat-desc");
  if(desc) desc.textContent = PAT.kind === "ppt"
    ? "등록된 형식 — 전부 인식에 쓰이고, ★ 첫 번째로 새 PPT를 만듭니다"
    : "등록된 형식 — 전부 인식에 쓰이고, ★ 첫 번째로 새 폴더를 만듭니다";
  patRenderSaved();
  const pal = el("pat-pal");
  if(pal){
    pal.innerHTML = "";   // 탭(폴더/PPT)마다 블록 구성이 다르다
    for(const [k, nm] of Object.entries(patFields())){
      const b = document.createElement("button");
      b.textContent = "+ " + nm;
      b.onclick = () => { if(!PAT.toks.some(t => t.t === "f" && t.k === k))
        PAT.toks.push({t: "f", k}); patRender(); };
      pal.appendChild(b);
    }
    const seps = ["-", "_", ".", " ", "(", ")"];
    for(const v of seps){
      const b = document.createElement("button");
      b.textContent = v === " " ? "␣ 공백" : v;
      b.onclick = () => { PAT.toks.push({t: "s", v}); patRender(); };
      pal.appendChild(b);
    }
    // 직접 입력 블록 — 모든 이름에 그대로 들어가는 글자라 생성(★)에도 쓴다.
    const bt = document.createElement("button");
    bt.textContent = "+ 글자 입력";
    bt.onclick = async () => {
      const v = (await uiPrompt("이름에 넣을 글자 (예: 교정, -final)") || "").trim();
      if(!v) return;
      if(/[{}\\/:*?"<>|]/.test(v)){
        el("pat-msg").textContent = '\\ / : * ? " < > | { } 는 글자에 못 씁니다';
        return;
      }
      PAT.toks.push({t: "s", v}); patRender();
    };
    pal.appendChild(bt);
    // 인식 전용 블록 — 손으로 만든 옛 폴더를 읽을 때만 쓰인다.
    const addR = (v) => { PAT.toks.push({t: "r", v}); patRender(); };
    const bs = document.createElement("button");
    bs.textContent = "+ 순번";
    bs.title = "숫자 1~3자리 — 새 이름을 만들 때는 없는 셈 칩니다";
    bs.onclick = () => addR("seq");
    pal.appendChild(bs);
    const br1 = document.createElement("button");
    br1.textContent = "* 이후 아무거나"; br1.onclick = () => addR("any");
    pal.appendChild(br1);
    const br2 = document.createElement("button");
    br2.textContent = "** 전부(구분자 포함)"; br2.onclick = () => addR("all");
    pal.appendChild(br2);
    for(const [c, nm] of [["d", "숫자"], ["c", "문자"]]){
      const b = document.createElement("button");
      b.textContent = `+ ${nm} n~m자리`;
      b.onclick = async () => {
        const r = (await uiPrompt(`${nm} 자릿수 범위 (예: 1-3)`, "1-3") || "").trim();
        if(/^\d+-\d+$/.test(r)) addR(c + r);
      };
      pal.appendChild(b);
    }
    // 조립한 형식을 목록 맨 앞에 추가 — 곧바로 새 폴더 생성용(★)이 된다
    el("pat-save").onclick = () => {
      // 인식 전용 블록이 있어도 맨 위(생성용)로 간다 — 생성 때는 그 블록을
      // 없는 셈 치고 만들기 때문이다.
      const pat = patString(), rest = PAT.saved.filter(p => p !== pat);
      patPost([pat, ...rest]);
    };
    el("pat-reset").onclick = () => patPost([]);
  }
  patRender();
}
el("btn-set").addEventListener("click", patLoad);

/* ── 업데이트 로그 · F&Q ─────────────────────────────────────────────────────
   내용은 정적 JSON([{title, date?, body}])이라 항목 추가에 코드 수정이 없다.
   토글은 <details> — 접기/펼치기·키보드 접근이 공짜다. */
const DOCS = {
  log: {title: "업데이트 로그", src: "/static/changelog.json"},
  faq: {title: "FAQ", src: "/static/faq.json"},
};

/* 본문의 **아주 작은** 마크다운만 그린다 — `` `코드` `` 와 `**굵게**`.

   본문은 JSON 에 든 글이라 innerHTML 로 쓰면 그 글이 그대로 화면 요소가 된다.
   그래서 문자열을 만들지 않고 **노드로 쌓는다**.

   왼쪽부터 한 글자씩 훑는다. 표기를 따로따로 훑으면 실제 데이터에서 깨진다:

   ① **굵게가 코드를 감싼다** — `**` + 백틱 + `**`. 코드를 먼저 떼어내면 양옆의
      별표가 고아가 되어 한참 뒤의 별표와 잘못 짝짓는다(문단이 통째로 굵어졌다).
      그래서 굵게 **안쪽을 다시 이 함수로** 그린다.
   ② **굵게 안에 별표가 있다** — `**PowerPoint 문서(*.pptx)**`. 닫는 표기를
      `indexOf` 로 찾으므로 홑별표는 그냥 지나간다.

   짝을 못 찾은 표기는 글자 그대로 둔다. 이 제품에는 `**(구분자까지 통째로)`
   라는 **블록 이름 자체가 별 두 개**라(F&Q 의 이름 양식 설명), 함부로 먹으면
   안내가 거짓이 된다. 줄을 넘어가서 짝짓지도 않는다. */
function inlineMd(text, parent){
  let i = 0, buf = "";
  const flush = () => {
    if(buf){ parent.appendChild(document.createTextNode(buf)); buf = ""; }
  };
  const closes = (open, from) => {           // 같은 줄 안에서만 닫는다
    const end = text.indexOf(open, from);
    const nl = text.indexOf("\n", from);
    return (end > from && (nl === -1 || end < nl)) ? end : -1;
  };
  while(i < text.length){
    if(text[i] === "`"){
      const end = closes("`", i + 1);
      if(end !== -1){
        flush();
        const c = document.createElement("code");
        c.textContent = text.slice(i + 1, end);
        parent.appendChild(c);
        i = end + 1; continue;
      }
    }
    if(text.startsWith("**", i)){
      const end = closes("**", i + 2);
      if(end !== -1){
        flush();
        const b = document.createElement("strong");
        inlineMd(text.slice(i + 2, end), b);   // 안쪽의 `코드` 도 그린다
        parent.appendChild(b);
        i = end + 2; continue;
      }
    }
    buf += text[i++];
  }
  flush();
}

async function openDoc(kind){
  const d = DOCS[kind];
  el("doc-title").textContent = d.title;
  const box = el("doc-list");
  box.textContent = "불러오는 중…";
  el("dlg-doc").showModal();
  let items;
  try{
    items = await (await fetch(`${d.src}?v=${Date.now()}`)).json();
  }catch(e){ box.textContent = "내용을 불러오지 못했습니다"; return; }
  // 최신순 — 날짜가 있으면 내림차순(YY.MM.DD 라 문자열 비교로 충분). 날짜가 없는
  // 항목(F&Q)은 파일에 적힌 순서 그대로다(sort 는 안정 정렬) — 새 항목을 위에 적으면 된다.
  items.sort((a, b) => (b.date || "").localeCompare(a.date || ""));
  box.innerHTML = "";
  for(const it of items){
    const dt = document.createElement("details");
    const sm = document.createElement("summary");
    sm.textContent = it.title || "";
    if(it.date){
      const w = document.createElement("span");
      w.className = "when"; w.textContent = it.date;
      sm.appendChild(w);
    }
    const bd = document.createElement("div");
    bd.className = "body";
    // ``` 로 감싼 구간만 고정폭으로 그린다 — 표는 열이 맞아야 읽히는데 본문
    // 글꼴은 가변폭이라 공백으로 맞춘 칸이 어긋난다. 넓으면 그 블록만 가로로
    // 스크롤되고 창은 안 넓어진다.
    (it.body || "").split("```").forEach((seg, i) => {
      if(i % 2){
        const pre = document.createElement("pre");
        pre.className = "mono";
        pre.textContent = seg.replace(/^\n|\n$/g, "");
        bd.appendChild(pre);
      }else if(seg){
        inlineMd(seg, bd);
      }
    });
    dt.append(sm, bd);
    box.appendChild(dt);
  }
  if(!items.length) box.textContent = "아직 항목이 없습니다";
}

el("btn-log").onclick = () => { openDoc("log"); el("doc-notice").hidden = false; };
el("btn-faq").onclick = () => { openDoc("faq"); el("doc-notice").hidden = true; };
el("doc-close").onclick = () => el("dlg-doc").close();
el("doc-notice").onclick = () => { el("dlg-doc").close(); showNotice(true); };

/* ── 업데이트 안내 — 버전마다 한 번 ──────────────────────────────────────────
   내용은 notice.json({version, title, body}). 닫으면 그 version 을 localStorage 에
   적어 두고 같은 버전에는 다시 띄우지 않는다. 업데이트 로그 창의 "안내문 다시
   보기"로는 언제든 다시 볼 수 있다. version 이 비어 있으면 아무것도 안 띄운다. */
const NOTICE_SEEN = "crocs-notice-seen";
async function showNotice(force = false){
  const dlg = el("dlg-notice"); if(!dlg) return;
  let n = null;
  try{ n = await (await fetch(`/static/notice.json?v=${Date.now()}`)).json(); }catch(e){ return; }
  if(!n || !n.version || !n.body) return;
  let seen = null; try{ seen = localStorage.getItem(NOTICE_SEEN); }catch(e){}
  if(!force && seen === n.version) return;
  el("notice-title").textContent = n.title || "업데이트 안내";
  const bd = el("notice-body"); bd.innerHTML = "";
  inlineMd(n.body, bd);
  el("notice-close").onclick = () => {
    try{ localStorage.setItem(NOTICE_SEEN, n.version); }catch(e){}
    dlg.close();
  };
  dlg.onclose = () => { try{ localStorage.setItem(NOTICE_SEEN, n.version); }catch(e){} };   // Esc 로 닫아도 본 것으로 친다
  if(!dlg.open) dlg.showModal();
}
setTimeout(() => showNotice(false), 700);

// ── 알림 배너 ───────────────────────────────────────────────────────────────
// 가중치가 없으면 무엇을 어디서 받는지, 새 버전이 있으면 무엇이 바뀌는지 알린다.
// 모달로 막지 않는다 — 가중치 없이도 초진 작업은 되고, 업데이트는 급하지 않다.
function banner(kind, html){
  const b = el("banner");
  b.className = "banner " + kind;
  b.innerHTML = html;
  b.hidden = false;
  // 이전 배너가 클릭 동작(업데이트)을 달아뒀을 수 있다 — 내용이 바뀌면 무효다.
  b.onclick = null; b.title = ""; b.style.cursor = "";
}

async function checkWeights(){
  const w = await api("/api/weights").catch(() => null);
  if(!w || w.ready) return;
  const bad = w.items.filter(i => i.state !== "ok");
  const rows = bad.map(i => `<li>${i.key} — ${i.detail || i.state}</li>`)
    .concat(w.strays.map(s => `<li>${s.name} — ${s.why}</li>`)).join("");
  banner("warn",
    `<b>모델 파일이 준비되지 않았습니다</b>
     <span class="grow">받은 파일을 <code>${w.drop_dir}</code> 에 넣고 다시 시작하세요.</span>
     <ul class="lst">${rows}</ul>`);
}

/* 확인이 실패하면 **사유를 보여준다.** 예전에는 조용히 돌아섰다 — 사용자 눈에는
   '최신입니다'와 똑같아서, 업데이트 통로가 끊긴 걸 아무도 몰랐다. */
/* 헤더의 버전 칩 — 켤 때 확인한 결과가 늘 보인다. 새 버전이면 누르면 설정의
   업데이트 페이지로 간다. */
function setVerChip(u){
  const c = el("hdr-ver"); if(!c) return;
  const l = c.querySelector(".lbl");
  c.hidden = false; c.classList.remove("new"); c.onclick = null;
  if(!u || !u.ok){ l.textContent = "버전 확인 불가"; c.style.color = "var(--ink3)"; return; }
  c.style.color = "";
  if(!u.has_update){ l.textContent = u.app_from ? `최신 버전 ${u.app_from}` : "최신 버전"; return; }
  l.textContent = u.app_to && u.app_to !== u.app_from ? `새 버전 ${u.app_to}` : "새 버전 있음";
  c.classList.add("new");
  c.onclick = () => { openSettings(); showSetPage("update"); };
}

async function checkUpdate(manual){
  const u = await api("/api/update/check").catch(() => null);
  setVerChip(u);
  if(!u || !u.ok){
    const why = (u && u.reason) || "서버가 응답하지 않습니다";
    // 켤 때는 개발용 설치본을 조용히 넘긴다. 눌러서 확인했으면 사유를 말해 준다 —
    // 아무 일도 안 일어나면 확인이 된 건지 알 수 없다.
    if(manual || !/개발용 설치본/.test(why))
      banner("warn", `<b>업데이트를 확인하지 못했습니다</b>
                      <span class="grow">${why}</span>`);
    return;
  }
  if(!u.has_update){
    if(manual)
      banner("info", `<b>최신 버전입니다</b>` +
        `<span class="grow">${u.app_from ? "v" + u.app_from : ""}</span>`);
    return;
  }
  const ver = u.app_to && u.app_to !== u.app_from
    ? `v${u.app_from} → <b>v${u.app_to}</b>` : `${u.behind}개 변경`;
  const wt = u.weights_changed.length
    ? `<br>모델도 갱신됩니다: ${u.weights_changed.join(", ")} — 업데이트 후 새로 받아야 합니다.` : "";
  const blocked = u.blocked ? `<span class="grow">${u.blocked}</span>` : "";
  banner("info",
    `<b>새 버전이 있습니다</b> <span>${ver}</span>
     ${blocked || '<span class="grow"></span>'}
     ${u.blocked ? (/직접 수정/.test(u.blocked)
        ? '<button class="btn" id="btn-upd-force">백업 후 업데이트</button>'
        : /확정하지 않은 작업/.test(u.blocked) ? '<button class="btn" id="btn-upd-open">작업 확인 후 업데이트</button>' : "")
        : '<button class="btn" id="btn-upd">업데이트</button>'}
     <ul class="lst">${u.log.slice(0,5).map(l => `<li>${l}</li>`).join("")}${wt}</ul>`);
  const b = el("btn-upd");
  if(b) b.onclick = () => doUpdate(false);
  const bo = el("btn-upd-open");
  if(bo) bo.onclick = updateOverOpenWork;
  const bf = el("btn-upd-force");
  if(bf) bf.onclick = async () => {
    if(await uiConfirm("직접 수정한 파일을 백업 폴더로 옮깁니다\n원본으로 되돌린 뒤 " +
               "업데이트합니다.", {ok: "백업 후 업데이트"})) doUpdate(true);
  };
  // 배너 자체도 누르면 업데이트 — 버튼이 작아서 지나치기 쉽다. 차단 사유가
  // 있을 때는 달지 않는다 (누를 수 있는 것처럼 보이면 안 된다).
  if(!u.blocked){
    const bn = el("banner");
    bn.style.cursor = "pointer";
    bn.title = "눌러서 업데이트";
    bn.onclick = () => doUpdate(false);   // 클릭 이벤트가 force 로 들어가지 않게
  }
}

/* 확정하지 않은 작업이 업데이트를 막을 때 — 무엇인지 사실만 보이고(누구 · 몇 장 · 단계 ·
   마지막 작업 시각), 버릴지 묻는다. 이 창의 작업이면 그렇게 말한다. 열린 창인지 짐작하지 않는다.
   버리면 확정 전 사진·조정은 사라진다(환자 폴더와 PPT 는 그대로). */
async function updateOverOpenWork(){
  const d = await api("/api/sessions/open").catch(() => null);
  const rows = (d && d.sessions) || [];
  if(!rows.length) return doUpdate(false);
  const ago = s => s < 90 ? "방금" : s < 3600 ? `${Math.round(s / 60)}분 전` : s < 86400 ? `${Math.round(s / 3600)}시간 전` : `${Math.round(s / 86400)}일 전`;
  const mine = SESSION && SESSION.session_id;
  const lines = rows.map(r =>
    `· ${r.who}${r.visit ? " " + r.visit : ""}${r.fast ? " (Fastest Lap)" : ""} — 사진 ${r.photos}장 · ${r.stage} · 마지막 작업 ${ago(r.idle_s)}` +
    (r.id === mine ? " (이 창)" : ""));
  const ok = await uiConfirm(
    `확정하지 않은 작업 ${rows.length}건이 업데이트를 막고 있습니다\n\n${lines.join("\n")}\n\n` +
    "버리고 업데이트하면 위 작업의 사진과 조정값이 사라집니다. 환자 폴더와 PPT 는 그대로입니다.\n" +
    "저장할 작업이 있으면 취소하고 그 창에서 먼저 확정 저장해 주세요.",
    {ok: "버리고 업데이트", danger: true});
  if(!ok) return;
  if(rows.some(r => r.id === mine)) resetSession();
  doUpdate(false, rows.map(r => r.id));
}

async function doUpdate(force, discard){
  if(doUpdate.busy) return;      // 배너와 버튼 양쪽에 달려 있다 — 중복 실행 방지
  doUpdate.busy = true;
  const b = el("btn-upd") || el("btn-upd-force");
  if(b){ b.disabled = true; b.textContent = "받는 중..."; }
  const r = await api("/api/update/apply", {method:"POST",
    headers:{"Content-Type":"application/json"},
    body: JSON.stringify({force: !!force, discard: Array.isArray(discard) ? discard : []})}).catch(() => null);
  if(!r || !r.ok){
    banner("warn", `<b>업데이트 실패</b> <span class="grow">${(r&&r.detail)||"알 수 없는 오류"}</span>`);
    doUpdate.busy = false;
    return;
  }
  banner("info", `<b>업데이트 완료</b> <span class="grow">${r.steps.join(" · ")}</span>
                  <button class="btn" id="btn-rs">다시 시작</button>`);
  el("btn-rs").onclick = async () => {
    await api("/api/update/restart", {method:"POST"}).catch(() => {});
    banner("info", "<b>다시 시작하는 중입니다.</b> <span class=grow>잠시 후 새로고침하세요.</span>");
  };
}
el("set-close").onclick = () => el("dlg-set").close();
/* ── 첫 실행 · 폴더 고르기 ───────────────────────────────────────────────
   저장 위치를 **묻고 시작한다.** 안 물으면 사용자는 자기 자료가 어디 쌓이는지
   모른 채 쓰기 시작하고, 나중에 백업하려 할 때 찾지 못한다. */
function firstRun(h){
  el("first-path").value = h.root || "";
  el("dlg-first").showModal();
}

/* 골라 둔 저장 위치가 지금 닿지 않는다 — 외장 드라이브를 뺐거나 드라이브
   문자가 바뀐 경우다. **첫 실행처럼 묻지 않는다**: 여기서 임시 위치를 확정하면
   설정에 남아 있던 그 경로가 덮여 사라지고, 환자 자료를 어디에 뒀는지 앱이
   잊는다. 꽂고 [다시 확인] 이 정상 경로다. */
function rootMissing(h){
  el("first-title").textContent = "저장 위치를 찾을 수 없습니다";
  el("first-sub").innerHTML =
    `설정에 적힌 위치에 닿지 못했습니다 — <span class="ident">${esc(h.root_missing)}</span>`;
  el("first-path").value = h.root_missing;
  el("first-tips").innerHTML =
    `<li>외장 드라이브라면 <b>연결한 뒤 [다시 확인]</b> 을 눌러 주세요</li>` +
    `<li>드라이브 문자가 바뀌었으면 <b>변경</b> 으로 새 경로를 고르세요</li>` +
    `<li>지금은 임시로 <span class="ident">${esc(h.root)}</span> 를 보고 있습니다 — ` +
    `여기서 확정하지 않으면 원래 위치는 그대로 남습니다</li>`;
  el("first-recheck").hidden = false;
  el("first-ok").textContent = "이 위치로 바꾸기";
  el("dlg-first").showModal();
}

el("first-recheck").onclick = async () => {
  const b = el("first-recheck");
  b.disabled = true; b.textContent = "확인 중…";
  const r = await api("/api/root/recheck", {method: "POST"}).catch(() => null);
  b.disabled = false; b.textContent = "다시 확인";
  if(r && r.ok){
    if(HEALTH) { HEALTH.root = r.root; HEALTH.root_missing = ""; }
    el("dlg-first").close();
    setRootLabel(r.root);
    loadPatients();
    return;
  }
  el("first-sub").innerHTML =
    `아직 닿지 못했습니다 — <span class="ident">${esc((r && r.path) || "")}</span><br>` +
    `연결을 확인한 뒤 다시 눌러 주세요.`;
};

/* 운영체제 폴더 창을 먼저 쓴다 — 사용자가 아는 그 창이다. 못 띄우는 환경
   (WSL 처럼 창이 다른 쪽에 뜨는 경우)에서는 서버가 즉시 실패를 돌려주고,
   호출부가 앱 안 폴더 트리로 물러난다. 매달려 있으면 "반응 없음" 으로 보인다.
   반환: 경로 | null(사용자 취소) | undefined(못 띄움 → 대체 화면) */
async function pickFolder(start){
  const r = await api("/api/pick-folder?start=" + encodeURIComponent(start || ""))
                  .catch(() => null);
  if(r && r.ok) return r.path;
  if(r && r.cancelled) return null;
  return undefined;
}

el("first-change").onclick = async () => {
  const got = await pickFolder(el("first-path").value);
  if(got === null) return;
  if(got === undefined){
    const host = el("set-picker");
    el("dlg-first").close();
    openSettings();
    host.hidden = false; drawRootPicker("", host);
    return;
  }
  el("first-path").value = got;
};

el("first-ok").onclick = async () => {
  const p = el("first-path").value.trim();
  if(!p){ uiAlert("저장할 폴더를 골라주세요"); return; }
  try{
    const r = await api("/api/root", {method:"POST",
      headers:{"Content-Type":"application/json"}, body: JSON.stringify({path:p})});
    if(HEALTH) HEALTH.root = r.root;
    el("dlg-first").close();
    loadPatients();
  }catch(e){ uiAlert("그 위치를 쓸 수 없습니다\n" + (e.message || e)); }
};

el("set-change").onclick = addRoot;
for(const b of el("set-theme").children) b.onclick = () => setTheme(b.dataset.t);
el("btn-refresh").onclick = loadPatients;
/* 정합·프레이밍은 **여기서** 돈다.

   분류 직후가 아니라 이 버튼에서 도는 이유: 정합은 "이 사진이 어느 자리에
   들어가는가"에 딸린 계산이고, 기준영상이 자리마다 다르다. 분류 직후에 돌리면
   사람이 좌·우를 고쳐도 틀린 자리에 맞춘 배치가 남는다. 배정이 확정되는 시점이
   바로 이 버튼이다.

   계산이 끝난 뒤에 화면을 넘긴다. 먼저 넘기고 뒤에서 채우면 더 빨라 보이지만,
   아직 계산 안 된 칸을 사용자가 손대는 순간 정합 결과가 그 편집을 덮는다.

   자리를 하나씩 부르는 것은 진행을 보이기 위해서다 — 서버도 한 번에 한 장씩
   추론하므로 묶어 보내도 빨라지지 않는다. 이미 계산한 자리는 서버가 건너뛴다. */
el("btn-toproc").onclick = async () => {
  // fast 는 슬롯별로 **병렬**이라 한 번만 부르고 진행은 폴링으로 본다.
  if(FAST) return fastRegister();
  const b = el("btn-toproc"), label = b.textContent;
  const todo = SLOTS.map(s => s.key).filter(k => primaryOf(k));
  b.disabled = true;
  // 진행 막대 — 슬롯을 차례로 정합하며 채운다. 남은 시간은 지금까지 걸린 평균으로 끝나는
  // 때(eta)를 어림해 1초마다 줄이고, 한 장이 끝날 때마다 다시 어림한다. 첫 장 전에는 잴 것이 없다.
  const prog = el("reg-progress"), stat = el("pre-stat");
  const info = visitInfo(), basis = info && info.basis ? info.basis : "";
  const t0 = performance.now(), done = [];
  let eta = 0;
  const leftText = () => eta ? ` · 약 ${Math.max(1, Math.ceil((eta - performance.now()) / 1000))}초 남음` : "";
  const tick = setInterval(() => { const n = el("reg-left"); if(n) n.textContent = leftText(); }, 1000);
  const draw = (i, cur) => {
    if(!prog) return;
    const now = performance.now(), rest = todo.length - done.length;
    eta = done.length && rest ? now + (now - t0) / done.length * rest : 0;
    prog.hidden = false;
    prog.innerHTML = `<div class="l"><span><b>${basis ? basis + "에 정합하는 중" : "정합하는 중"}</b> · 같은 치아가 같은 자리에 오도록 맞춥니다</span>` +
      `<span>${done.length} / ${todo.length}<span id="reg-left">${leftText()}</span></span></div>` +
      `<div class="bar"><i style="width:${Math.round(done.length / todo.length * 100)}%"></i></div>` +
      `<div class="pips">` + todo.map(k => `<span class="pip${done.includes(k) ? " ok" : k === cur ? " run" : ""}">` +
        `${done.includes(k) ? "✓ " : k === cur ? "● " : ""}${slotNm(k)}</span>`).join("") + `</div>`;
  };
  if(stat) stat.hidden = true;
  const sid = SESSION.session_id;
  try{
    for(let i = 0; i < todo.length; i++){
      // 어느 자리를 하고 있는지 이름으로 보여준다. 한 자리에 1초 넘게 걸리는
      // 단계라 숫자만 도는 것보다 "지금 상악" 이 훨씬 덜 답답하다.
      draw(i, todo[i]);
      b.textContent = `정합 중… ${slotNm(todo[i])} (${i + 1}/${todo.length})`;
      const r = await api(`/api/register/${sid}`,
        {method: "POST", headers: {"Content-Type": "application/json"},
         body: JSON.stringify({slots: [todo[i]]})});
      if(!applyState(sid, r)) return;      // 정합하는 사이 이 작업을 떠났다
      done.push(todo[i]);
    }
    draw(todo.length, null);
  }catch(e){
    preMsg(`정합에 실패했습니다: ${e.message}`, "err");
  }finally{
    clearInterval(tick);
    b.disabled = false; b.textContent = label;
    if(prog) prog.hidden = true;
    if(stat) stat.hidden = false;
  }
  renderVisitBadges();   // 예상 기준 → 실제로 정합에 쓰인 기준으로 갱신
  showView("proc");
  // 판을 그리기 전에 노트를 확보해 두면 십자뷰가 뜨는 순간부터 박스가 얹혀 있다.
  if(!NOTES) loadNotes();
  syncTabs();            // 추가 작업용 상자에 사진이 있으면 그 탭이 열린다
  drawBoard();
};

/* ══ Finalize & Save ═════════════════════════════════════════════════════════
   저장 전에 "무엇이 어떤 이름으로 생기는지"를 서버(_build_plan)에서 그대로 받아
   보여준다. 화면이 파일명을 따로 조립하지 않는다 — 갈라지면 검토가 거짓말이 된다. */
const slotNm = k => (SLOTS.find(s => s.key === k) || {}).nm || k;

/* 저장 화면의 버튼 세 개를 지금 상태에 맞춘다 — 한 곳에서만 정한다.

   윗줄 둘은 **확정 전에 쓰는 것**이다: PPT로 만들어 눈으로 보고, 고칠 게 있으면
   검수·조정으로 돌아간다. 그 왕복이 끝난 뒤에 누르는 아랫줄이 확정 저장이고,
   그건 되돌릴 수 없다 — 환자 폴더에 사진과 슬라이드가 한 번에 기록된다. */
function syncFinButtons(planned){
  const open = el("btn-openppt"), back = el("btn-back-proc");
  if(!open || !back) return;
  // 돌아가기는 언제나 열어 둔다 — 검토를 못 불러왔어도 되돌아갈 길은 있어야 한다.
  back.disabled = !SESSION;
  // 미리보기는 검토를 받아 온 뒤에만. 그 전에는 무엇으로 만들지가 정해지지 않았다.
  open.disabled = !(SESSION && planned);
}

/* 저장 검토 — 요약 카드(환자 · 차수 · 정합 · PPT와 위치 · 사진 폴더 · 저장 위치)와
   썸네일 표(자리 · 파일 · 조정값). 값은 전부 서버의 계획과 세션에서 온다. */
const ROUND = (v, d) => Math.round(v * Math.pow(10, d)) / Math.pow(10, d);
function editorNote(ed, flip, init){
  const parts = [];
  if(ed && (Math.abs(ed.angle) > .05 || Math.abs(ed.scale - 1) > .005 || Math.abs(ed.dx) > .5 || Math.abs(ed.dy) > .5))
    parts.push(`회전 ${ROUND(ed.angle, 1)}° · ${Math.round(ed.scale * 100)}% · ${Math.round(ed.dx)}, ${Math.round(ed.dy)}px`);
  else parts.push(init === "registered" ? "정합 구도" : init === "model" ? "자동 구도" : init === "manual" ? "손으로 맞춤" : "조정 없음");
  if(flip) parts.push("상하반전");
  return parts.join(" · ");
}
function planSummary(p){
  const ids = SESSION && SESSION.ids || {};
  const visit = p.visit || (SESSION && SESSION.visit) || "";
  const mode = p.mode || (SESSION && SESSION.mode) || "";
  const info = visitInfo();
  const regd = p.slots.filter(x => !x.empty && x.initial === "registered").length;
  const photoDirs = [...new Set(p.slots.filter(x => !x.empty).map(x => dirPart(x.file)).filter(Boolean))];
  const extraDir = p.extra_dir || (p.extras && p.extras.length ? dirPart(p.extras[0].file) : "");
  const rawDir = [...new Set(p.slots.filter(x => x.raw).map(x => dirPart(x.raw)).filter(Boolean))][0];
  return `<div class="finsum">
    <dl>
      <dt>환자</dt><dd><b>${esc(ids.name || (picked && picked.name) || "")}</b> · ${esc(ids.ortho_id || "")} · <code>${esc((picked && picked.folder) || p.patient_dir.split("/").pop())}</code></dd>
      <dt>차수</dt><dd><b>${esc(visit)}</b> · ${mode === "first" ? "초진" : "재진"}${p.label ? ` · 라벨 <code>${esc(p.label)}</code>` : ""}</dd>
      <dt>정합</dt><dd>${mode === "first" ? "초진 — 프레이밍 모델로 구도를 잡았습니다"
        : p.ref_visit === REF_LABEL ? `기준 사진에 정합 · ${regd}장 정합됨`
        : p.ref_visit ? `기준 ${esc(p.ref_visit)} 차수 · ${regd}장 정합됨` : info && info.basis ? esc(info.basis) : "기준 없음"}</dd>
    </dl>
    <dl>
      <dt>PPT</dt><dd><code>${esc(p.ppt)}</code>${p.ppt_exists
        ? `<span class="pos">${p.insert_after == null ? "" : p.insert_after === 0 ? "맨 앞에 " : `${p.insert_after}번 뒤에 `}1장 추가${p.ppt_slides ? ` → ${p.ppt_slides + 1}장` : ""}</span>`
        : `<span class="pos new">새로 만듦</span>`}</dd>
      <dt>사진</dt><dd>${photoDirs.length ? photoDirs.map(d => `<code>${esc(d)}/</code>`).join(" ") : "환자 폴더 바로 아래"} ${p.slots.filter(x => !x.empty).length}장${p.extras.length ? ` · 추가 작업용 ${p.extras.length}장${extraDir && !photoDirs.includes(extraDir) ? ` <code>${esc(extraDir)}/</code>` : ""}` : ""}${rawDir ? ` · 원본 <code>${esc(rawDir)}/</code>` : ""}</dd>
      <dt>저장 위치</dt><dd><code>${esc(p.patient_dir)}</code>${p.patient_dir_exists ? "" : ` <span class="aux">확정할 때 만들어집니다</span>`}</dd>
    </dl>
  </div>`;
}
function planRow(thumb, name, file, note, cls){
  return `<div class="fr${cls ? " " + cls : ""}">` +
    (thumb ? `<img src="${thumb}" alt="" loading="lazy">` : `<span class="ico"></span>`) +
    `<b>${name}</b><code>${esc(file)}</code><span class="r">${note}</span></div>`;
}
async function loadPlan(){
  el("btn-commit").disabled = true;
  await flushSaves();          // 검수에서 막 고친 값이 서버에 닿은 뒤에 계획을 받는다
  if(FAST) return fastLoadPlan();
  const body = el("fin-body"), err = el("fin-err"), btn = el("btn-commit");
  err.textContent = ""; btn.disabled = true; btn.textContent = "확정 저장"; syncFinButtons(false);
  if(!SESSION){ body.innerHTML = `<div class="ph">세션이 없습니다</div>`; return; }
  body.innerHTML = `<div class="ph">불러오는 중…</div>`;
  try{
    const p = await api(`/api/plan/${SESSION.session_id}`);
    p.extras = p.extras || [];
    renderVisitBadges();
    const rows = [];
    for(const s of p.slots){
      const nm = slotNm(s.slot);
      if(s.empty){ rows.push(planRow(null, nm, "", "빈 자리 · 이대로 확정하면 이 칸은 비워 둡니다", "miss")); continue; }
      const ph = primaryOf(s.slot);
      rows.push(planRow(ph ? ph.card || ph.thumb : null, nm, s.file,
        editorNote(s.editor || (ph && ph.editor), s.flip_v != null ? s.flip_v : ph && ph.flip_v, s.initial) + (s.extras.length ? ` · 추가 촬영본 ${s.extras.length}장` : "")));
      for(const x of s.extras){
        const xp = photoOf(x.pid);
        rows.push(planRow(xp ? xp.card || xp.thumb : null, "추가 촬영본", x.file, "조정 없이 원본 그대로", "sub"));
      }
    }
    p.extras.forEach((x, i) => {
      const xp = photoOf(x.pid);
      rows.push(planRow(xp ? xp.card || xp.thumb : null, `추가 작업용 ${i + 1}`, x.file, editorNote(x.editor, !!x.flip_v, "manual") + " · 슬라이드에 넣지 않음"));
    });
    for(const f of p.cells || []){
      const c = cellOf(f.cell), fp = photoOf(f.pid);
      rows.push(planRow(fp ? fp.card || fp.thumb : null, f.label, f.file, c ? `${slideName(c)} · ${posName(c.pos)}` : ""));
    }
    for(const f of p.faces){
      // 케이스 덱에 놓인 얼굴은 그 자리를 말한다 — "PPT 미삽입" 은 정말로 안 들어갈 때만
      const c = f.cell ? cellOf(f.cell) : null;
      const where = c ? `${slideName(c)} · ${posName(c.pos)}` : f.cell ? `슬라이드 자리 ${esc(f.cell)}` : "슬라이드에 넣지 않음 · 파일로만 저장";
      const fp = photoOf(f.pid);
      rows.push(planRow(fp ? fp.card || fp.thumb : null, "얼굴", f.file, where, c ? "" : "dim"));
    }
    if(!p.faces.length && (SESSION.mode !== "first"))
      rows.push(planRow(null, "얼굴", "없음", "재진에는 얼굴 슬라이드를 만들지 않습니다", "dim"));
    const raws = p.slots.filter(x => x.raw).length;
    if(raws) rows.push(planRow(null, "원본", `${dirPart(p.slots.find(x => x.raw).raw) || "환자 폴더"}/ (${raws}장)`, "조정 전 원본 · 설정에서 끌 수 있습니다", "dim"));
    body.innerHTML = planSummary(p) + `<div class="fintab">${rows.join("")}</div>`;
    if(p.missing.length)
      err.textContent = `빈 자리 ${p.missing.length}곳 — ${p.missing.map(slotNm).join(", ")}. 채우고 오거나, 이대로 확정할 수 있습니다.`;
    btn.disabled = false;
    btn.textContent = p.missing.length ? `빈 자리 ${p.missing.length}곳 두고 확정` : "확정 저장";
    syncFinButtons(true);
    // 사진이 실제로 떨어질 폴더는 계획이 정한다 — 차수별 하위 폴더일 수도, 환자
    // 폴더 바로 아래일 수도 있다(설정). PPT 도 마찬가지로 하위 폴더의 기존 덱에
    // 이어쓰는 경우가 있어, 이름만 보지 않고 계획의 상대경로에서 폴더를 뗀다.
    const anyPhoto = p.slots.find(x => !x.empty) || p.faces[0];
    FINDIRS = {folder: (picked && picked.folder) || "",
               photos: anyPhoto ? dirPart(anyPhoto.file) : "",
               ppt: dirPart(p.ppt), pptfile: p.ppt, committed: false,
               exists: !!p.patient_dir_exists};
    syncFinDirButtons();
    const m = el("fin-after-msg"); if(m) m.textContent = p.patient_dir_exists ? "" : "초진은 확정 저장 뒤에 폴더가 생깁니다";
    el("btn-home-fin").classList.remove("primary");
  }catch(e){
    body.innerHTML = `<div class="ph">불러오지 못했습니다</div>`;
    err.textContent = e.message;
    FINDIRS = null; syncFinDirButtons();
  }
}

el("btn-tofin").onclick = () => { showView("fin"); loadPlan(); };
el("btn-back-proc").onclick = () => showView("proc");

/* 저장 탭의 '사진 폴더 열기 · PPT 폴더 열기' 가 열 곳. 환자 폴더 이름과 그 안의
   상대 경로로 들고 있는다 — 절대 경로를 브라우저에 들려 보내면 서버가 그걸 그대로
   믿어야 한다. 확정 뒤에도 살아 있어야 한다: 세션은 정리돼도 폴더는 남고, 방금
   저장한 것을 보러 가는 게 이 두 버튼의 본래 쓰임이다. */
let FINDIRS = null;
function dirPart(f){ const i = String(f || "").lastIndexOf("/"); return i < 0 ? "" : String(f).slice(0, i); }

/* **초진은 확정 저장 전까지 환자 폴더가 없다.** 폴더를 만드는 곳은 저장 트랜잭션
   하나뿐이라(storage.Transaction.commit), 그 전에는 열 폴더가 아예 없다. 재진은
   목록에서 고른 폴더라 처음부터 있다. 그래서 계획이 알려주는 patient_dir_exists
   를 보고 셋을 함께 켜고 끈다 — 눌러서 실패하느니 꺼져 있는 편이 낫다.

   확정 뒤에는 picked 가 비지만 FINDIRS 가 남아, 셋 다 방금 저장한 그 환자를
   계속 가리킨다. 세션은 사라져도 폴더는 그때 비로소 생겨 있다.

   함수 선언으로 둔다 — resetSession · openPatient 가 이 줄보다 **위에서**
   syncFinDirButtons 를 부른다. const 화살표면 TDZ 에 걸린다. */
function finFolder(){ return (FINDIRS && FINDIRS.folder) || (picked && picked.folder) || ""; }

function syncFinDirButtons(){
  const btns = [el("btn-open-patient"), el("btn-open-photos"), el("btn-open-pptdir")];
  if(btns.some(b => !b)) return;
  // 환자 없이 저장하는 진행은 열 폴더가 하나뿐이고, 그 자리가 저장 루트 밖일 수도
  // 있다 — 루트 기준 상대경로로 여는 아래 길로는 닿지 않는다.
  if(FAST && !picked) return fastSyncDirButtons(btns);
  const ready = !!(finFolder() && FINDIRS && FINDIRS.exists);
  for(const b of btns){
    b.disabled = !ready;
    if(b.id === "btn-open-pptdir"){
      // PPT 는 **확정 뒤에만** 연다 — PowerPoint 가 덱을 잡고 있으면 확정 저장이 쓰지 못한다
      const ok = ready && FINDIRS.committed && FINDIRS.pptfile;
      b.disabled = !ok;
      b.title = ok ? "PowerPoint 로 엽니다" : "확정 저장 뒤에 열 수 있습니다 — 열려 있으면 저장하지 못합니다";
      continue;
    }
    b.title = ready ? "탐색기에서 폴더를 엽니다"
      : FINDIRS ? `확정 저장을 하면 ${FAST && !picked ? "저장" : "환자"} 폴더가 만들어집니다`
                  + " — 그 뒤에 열 수 있습니다"
                : "저장 검토를 불러오면 켜집니다";
  }
}

/* which: "" = 환자 폴더 · "photos" · "ppt" */
async function openFinDir(which, btn){
  if(FAST && !picked) return fastOpenDir(btn);
  const folder = finFolder(); if(!folder) return;
  const err = el("fin-err");
  err.textContent = ""; btn.disabled = true;
  try{
    const r = await api("/api/open-dir", {method:"POST",
      headers:{"Content-Type":"application/json"},
      body: JSON.stringify({folder, sub: which ? ((FINDIRS && FINDIRS[which]) || "") : ""})});
    // 확정 전에는 차수 폴더가 아직 없다. 서버가 환자 폴더로 물러섰으면 그렇다고
    // 적는다 — 아무 말도 없으면 "왜 다른 폴더가 떴지" 로 끝난다.
    if(r.fallback)
      err.textContent = `아직 만들어지지 않은 폴더라 환자 폴더를 열었습니다 — ${r.opened}`;
  }catch(e){
    err.textContent = e.message || "폴더를 열지 못했습니다";
  }finally{
    btn.disabled = false;
    syncFinDirButtons();
  }
}
el("btn-open-patient").onclick = e => openFinDir("", e.currentTarget);
el("btn-open-photos").onclick = e => openFinDir("photos", e.currentTarget);
el("btn-open-pptdir").onclick = async e => {
  const btn = e.currentTarget, err = el("fin-err"), folder = finFolder();
  if(!folder || !FINDIRS || !FINDIRS.pptfile) return;
  err.textContent = ""; btn.disabled = true;
  try{
    const r = await api("/api/open-file", {method:"POST", headers:{"Content-Type":"application/json"},
      body: JSON.stringify({folder, sub: FINDIRS.pptfile})});
    if(r.fallback) err.textContent = `PowerPoint 로 열지 못해 폴더를 열었습니다 — ${r.opened}`;
  }catch(e2){ err.textContent = e2.message || "PPT 를 열지 못했습니다"; }
  finally{ syncFinDirButtons(); }
};

/* 확정 저장하면 나올 그 PPT 를 임시로 만들어 파워포인트로 연다. 환자 폴더에는
   아무것도 쓰지 않는다 — 화면에서 보던 것과 실제 슬라이드가 같은지 눈으로
   확인하고, 고칠 게 있으면 검수·조정으로 돌아가라고 있는 단계다.

   덱을 통째로 복사해 만드는 일이라 초 단위로 걸린다 — 그동안 버튼을 잠가
   두지 않으면 사람이 여러 번 눌러 파워포인트 창이 여럿 뜬다. */
el("btn-openppt").onclick = async () => {
  const b = el("btn-openppt"), err = el("fin-err"), label = b.textContent;
  if(!SESSION) return;
  err.textContent = ""; b.disabled = true; b.textContent = "만드는 중…";
  try{
    const r = await api(`/api/preview/${SESSION.session_id}`, {method:"POST"});
    // 파일을 못 열어 폴더로 물러선 경우 — 무엇을 열어야 하는지 짚어 준다.
    // 아무 말도 없으면 "폴더가 왜 떴지" 로 끝난다.
    if(r.opened === "folder")
      err.textContent = `PPT를 바로 열지 못해 폴더를 열었습니다 — ${r.ppt} 를 여세요`;
  }catch(e){
    err.textContent = e.message || "미리보기를 열지 못했습니다";
  }finally{
    b.textContent = label; syncFinButtons(true);
  }
};

el("btn-commit").onclick = async () => {
  if(FAST) return fastCommit();
  const err = el("fin-err"), btn = el("btn-commit");
  err.textContent = ""; btn.disabled = true; btn.textContent = "저장 중…";
  try{
    let r;
    const sid = SESSION.session_id, q = new URLSearchParams();
    while(!r){
      try{
        r = await api(`/api/commit/${sid}?${q}`, {method:"POST"});
      }catch(e){
        const why = e.status === 409 && e.data?.error;
        // 빈 슬롯은 막지 않는다 — 사진이 없는 날도 있다. 대신 반드시 되묻는다.
        if(why === "missing_slots"){
          const nm = (e.data.missing || []).map(slotNm).join(", ");
          if(!await uiConfirm(`빈 자리가 있습니다 — ${nm}\n이 칸은 비워 둔 채 사진과 슬라이드를 기록합니다.`, {ok: "이대로 확정", danger: true})){
            btn.textContent = `빈 자리 ${(e.data.missing || []).length}곳 두고 확정`; btn.disabled = false; return;
          }
          q.set("allow_missing", "true");
        }else if(why === "saved_meanwhile"){
          if(!await uiConfirm(`${e.data.detail}\n덮어쓰면 그때 저장한 사진이 지금 사진으로 바뀝니다.`, {ok: "덮어쓰기", danger: true})){
            btn.textContent = "확정 저장"; btn.disabled = false; return;
          }
          q.set("overwrite", "true");
        }else throw e;
      }
    }
    el("fin-body").innerHTML =
        `<div class="findone">${ICON.check}<b>사진 ${(r.files || []).filter(f => /\.(jpe?g|png)$/i.test(f)).length}장${/\.pptx$/i.test((r.files || []).join(" ")) ? "과 슬라이드 1장" : ""}을 기록했습니다</b> · <code>${esc(r.patient_dir)}</code></div>`
      + `<div class="fintab">${(r.files || []).map(f => `<div class="fr"><span class="ico ok">${ICON.check}</span><b>${/\.pptx$/i.test(f) ? "PPT" : "사진"}</b><code>${esc(f)}</code><span class="r okc">✓ 저장됨</span></div>`).join("")}</div>`;
    el("btn-home-fin").classList.add("primary");
    const m = el("fin-after-msg"); if(m) m.textContent = "방금 저장한 것을 보러 갑니다";
    el("fin-visit").hidden = false;
    el("fin-visit").dataset.tone = "done";
    el("fin-visit").textContent = `차수 ${vn(r.visit, picked)} 저장됨`;
    setStep("fin", "done", "완료");
    // 서버가 세션을 정리했다. 화면도 같이 비워야 유령 상태가 남지 않는다.
    const saved = picked && picked.folder;
    // 세션은 버리되 폴더 경로는 살려 둔다 — 방금 저장한 것을 보러 가는 게 아래
    // 세 버튼의 본래 쓰임이다. resetSession 이 FINDIRS 를 지우므로 되돌려 놓는다.
    // 여기서 환자 폴더가 **비로소 만들어졌다** — 셋을 켜도 되는 시점이 지금이다.
    const dirs = FINDIRS ? {...FINDIRS, folder: saved || FINDIRS.folder, exists: true, committed: true} : null;
    resetSession();
    FINDIRS = dirs; syncFinDirButtons();
    btn.textContent = "확정 저장";
    // 방금 저장한 환자를 **다시 그린다.** 목록만 새로 받으면 오른쪽 상세는 확정
    // 전 화면(옛 차수 이력·옛 폴더 내용)이 그대로 남아, 사람이 새로고침해야
    // 방금 만든 파일이 보였다.
    await loadPatients();
    if(saved) await openPatient(saved);   // 덱이 바뀌었으니 차수를 다시 읽는다
  }catch(e){
    err.textContent = e.message || "저장 실패";
    btn.textContent = "확정 저장"; btn.disabled = false;
  }
};
addEventListener("paste", e => {
  if(VIEW !== "setup" || !picked) return;
  const files = [...(e.clipboardData?.files || [])].filter(f => f.type.startsWith("image/"));
  if(files.length){ e.preventDefault(); addFiles(files); }
});
/* 홈화면 — 검색어와 선택을 지우고 환자 목록만 남긴다. 저장 위치와 정렬은
   건드리지 않는다: 위치를 되돌리면 엉뚱한 폴더에 저장하게 되고, 정렬은
   localStorage 에 남는 개인 취향이다.

   세션은 **반쯤 버릴 수 없다.** 선택만 풀면 헤더의 환자 칩은 그 환자를 계속
   가리키는데 사진은 어디에도 안 담긴다(스테이징이 picked 를 본다) — 화면이 서로
   다른 말을 하게 된다. 그래서 세션은 늘 통째로 버린다.

   되묻는 것은 **담아둔 사진이 있을 때뿐**이다. 사진 없는 빈 세션(새 환자를 등록만
   해 둔 직후가 대부분이다)은 잃을 것이 없다 — 사진도 편집값도 없고, 환자 폴더는
   이미 만들어져 그대로 남는다. 거기서도 경고를 띄우면 사람이 확인 창을 습관적으로
   지나치게 되고, 그러면 정작 사진을 잃는 순간에도 안 읽는다. */
/* 홈화면으로. 저장 검토에서도 부른다 — 확정한 뒤 다음 환자로 가는 길이,
   화면 위쪽으로 되짚어 올라가는 것뿐이면 번거롭다. 확정 뒤에는 담아둔 사진이
   없으므로 묻지 않고 바로 돌아간다. */
async function goHome(){
  if(!await okToDrop("홈화면으로 돌아갈까요?", "홈화면으로")) return;
  resetSession();
  el("find").value = "";
  showView("setup");          // 저장 검토에서 눌렀으면 화면도 함께 돌아온다
  drawList();                 // 필터가 풀린 목록 · 선택 표시도 함께 지워진다
  drawDetail();
  el("find").focus();         // 다음 환자는 대개 이름으로 찾는다
}

el("btn-home").onclick = goHome;
/* 기존 화면 — 같은 탭에서 떠난다. 버리기로 했으면 홈화면처럼 비우고 간다. */
{ const bc = el("btn-classic");
  if(bc) bc.onclick = async e => {
    if(!hasUnsaved()) return;
    e.preventDefault();
    if(!await okToDrop("기존 화면으로 갈까요?", "기존 화면으로")) return;
    resetSession(); drawDetail();
    location.href = bc.href;
  }; }
el("btn-home-fin").onclick = goHome;
el("find").oninput = drawList;
el("sort").value = localStorage.getItem("plist_sort") || "new";
el("sort").onchange = () => { localStorage.setItem("plist_sort", el("sort").value); drawList(); };

syncThemeSeg();
bindEditor();
bindFaceEditor();
drawDetail();
loadPatients();
showView("setup");
api("/api/health").then(h => {
  HEALTH = h;
  if(h.needs_setup) firstRun(h);
  else if(h.root_missing) rootMissing(h);
}).catch(() => {});
api("/api/prefs").then(p => {
  if(p && p.letterbox_color){ LETTERBOX = "#" + p.letterbox_color; redrawBoardSlots(); }
}).catch(() => {});
checkWeights();
setTimeout(checkUpdate, 3000);   // 네트워크를 쓰므로 첫 화면을 막지 않는다
api("/api/case/layout").then(l => { CASE = l; syncTabs(); }).catch(() => {});
