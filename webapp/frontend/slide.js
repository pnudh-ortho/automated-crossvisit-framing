/* 편집 문서의 장 하나를 그린다. Template Hub 의 카드 · 칸 편집 · 검수 화면의 바탕이 모두
   이 그림이다. 서버의 deck_build.py 가 같은 칸 목록으로 PPT 를 만든다 — 한쪽을 고치면
   다른 쪽도 고친다. */
const CrocsSlide = (() => {
  const K = 40;                       // 1cm = 40 단위. 작은 글자가 브라우저 최소 크기에 걸리지 않게
  const PT = 2.54 / 72;               // 1pt = 몇 cm
  const FONT = `"Malgun Gothic","맑은 고딕","Apple SD Gothic Neo",Pretendard,"Noto Sans KR",sans-serif`;
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
  const n = v => +(v * K).toFixed(2);
  const SAMPLE = {"io.front": "front", "io.right": "right", "io.left": "left", "io.upper": "upper", "io.lower": "lower"};
  const NAMES = {"io.front": "정면", "io.right": "우측", "io.left": "좌측", "io.upper": "상악", "io.lower": "하악"};
  const VALUES = {name: "홍길동", ortho_id: "12345", hospital_id: "123456789", age: "24", sex: "F", cc: "덧니",
                  months_tx: "9", months_rx: "9", months_app: "9"};
  let uid = 0;

  function tagName(tag){
    if(!tag) return "태그 없음";
    if(tag.startsWith("first.")) return "초진 " + tagName(tag.slice(6));
    if(tag.startsWith("face.")) return "얼굴 " + tag.slice(5);
    return NAMES[tag] || (tag.startsWith("x.") ? tag.slice(2) : tag);
  }
  function sample(tag){
    const first = tag.startsWith("first."), t = first ? tag.slice(6) : tag;
    let f = SAMPLE[t] ? SAMPLE[t] + (first ? "0" : "") : "";
    if(t.startsWith("face.")) f = "face" + ((+t.slice(5) - 1) % 4 + 1);
    if(t.startsWith("x.파노라마")) f = "pano";
    if(t.startsWith("x.세팔로")) f = "ceph";
    const cut = ["Axial", "Coronal", "Sagittal"].findIndex(k => t.startsWith("x." + k));
    if(cut >= 0) f = "cut" + cut;
    return f ? `/static/hub/${f}.jpg` : null;
  }
  function date(ymd, fmt){
    const [y, m, d] = ymd, two = v => String(v).padStart(2, "0");
    return [["yyyy", y], ["yy", two(y % 100)], ["mm", two(m)], ["dd", two(d)], ["m", m], ["d", d]]
      .reduce((s, [k, v]) => s.replace(new RegExp(`(?<![a-z])${k}(?![a-z])`, "g"), v), fmt);
  }
  /* 미리보기에 넣을 값. 실제 작업에서는 서버가 준 값(tokens)을 쓴다 */
  const demo = label => ({...VALUES, date: date([2026, 12, 27], (label || {}).date || "yyyy.mm.dd"),
    first_date: date([2026, 3, 7], (label || {}).date || "yyyy.mm.dd"),
    visit: {num: "12", letter: "L", none: ""}[(label || {}).visit || "num"]});
  function fill(text, values){
    return String(text || "").split("\n").map(line => {
      const keys = [...line.matchAll(/\{([a-z_]+)\}/g)].map(m => m[1]);
      if(!keys.length) return line;
      if(!keys.some(k => values[k])) return "";
      const out = line.replace(/\{([a-z_]+)\}/g, (_, k) => values[k] || "");
      return keys.every(k => values[k]) ? out : out.replace(/^[ ·|/,-]+|[ ·|/,-]+$/g, "");
    }).join("\n");
  }
  const lum = h => { const v = [0, 2, 4].map(i => parseInt(h.slice(i, i + 2), 16)); return v[0] * .299 + v[1] * .587 + v[2] * .114; };
  const color = (c, pal) => "#" + (pal[c] || String(c || "000000").replace("#", ""));

  function text(e, pal, value, extra = ""){
    const p = n(e.pad || 0), size = n((e.pt || 18) * PT);
    return `<foreignObject x="${n(e.x)}" y="${n(e.y)}" width="${Math.max(1, n(e.w))}" height="${Math.max(1, n(e.h))}">` +
      `<div xmlns="http://www.w3.org/1999/xhtml" style="box-sizing:border-box;width:100%;height:100%;padding:${p}px;overflow:visible;` +
      `font:${e.i ? "italic " : ""}${e.b ? 700 : 400} ${size}px/1.3 ${esc((e.font ? `"${e.font.replace(/["\\]/g, "")}",` : "") + FONT)};` +
      `color:${color(e.color || "ink", pal)};text-align:${{c: "center", r: "right"}[e.align] || "left"};white-space:pre-wrap;` +
      `word-break:break-word;letter-spacing:0;${e.fill ? `background:${color(e.fill, pal)};` : ""}${extra}">${esc(value)}</div></foreignObject>`;
  }

  function el(e, o){
    const {pal, values} = o, box = `x="${n(e.x)}" y="${n(e.y)}" width="${n(e.w)}" height="${n(e.h)}"`;
    if(e.t === "photo"){
      const src = o.photos === false ? null : sample(e.tag || "");
      const r = (e.r || 0) / 100 * Math.min(e.w, e.h) * K, id = r ? `c${++uid}` : "";
      const clip = r ? `<clipPath id="${id}"><rect ${box} rx="${r}"/></clipPath>` : "";
      const body = src
        ? `<image ${box} href="${src}" preserveAspectRatio="xMidYMid ${e.fit === "whole" ? "meet" : "slice"}"/>`
        : `<rect ${box} fill="${color("panel", pal)}"/><text x="${n(e.x + e.w / 2)}" y="${n(e.y + e.h / 2)}" fill="${color("ink", pal)}" ` +
          `opacity=".55" font-family='${FONT}' font-size="${n(Math.min(.62, e.w / 5))}" text-anchor="middle" dominant-baseline="middle">${esc(tagName(e.tag))}</text>`;
      return clip + `<g${r ? ` clip-path="url(#${id})"` : ""}>${body}</g>` +
        (e.bw ? `<rect ${box} rx="${r}" fill="none" stroke="${color(e.bc || "line", pal)}" stroke-width="${n(e.bw * PT)}"/>` : "");
    }
    if(e.t === "text") return text(e, pal, fill(e.text, values));
    if(e.t === "rect"){
      const r = (e.r || 0) / 100 * Math.min(e.w, e.h) * K;
      return `<rect ${box} rx="${r}" fill="${e.fill ? color(e.fill, pal) : "none"}"` +
        (e.bw ? ` stroke="${color(e.bc || "line", pal)}" stroke-width="${n(e.bw * PT)}"` : "") + `/>`;
    }
    if(e.t === "line")
      return `<line x1="${n(e.x)}" y1="${n(e.y)}" x2="${n(e.x + e.w)}" y2="${n(e.y + e.h)}" stroke="${color(e.color || "ink", pal)}" ` +
        `stroke-width="${Math.max(.8, n((e.lw == null ? .75 : e.lw) * PT))}"/>`;
    if(e.t === "table"){
      const rows = e.rows || [], cols = Math.max(1, ...rows.map(r => r.length)), h = e.h / Math.max(1, rows.length);
      const f = e.cols && e.cols.length === cols ? e.cols : Array(cols).fill(1 / cols), sum = f.reduce((a, b) => a + b, 0) || 1;
      let out = e.head ? `<rect x="${n(e.x)}" y="${n(e.y)}" width="${n(e.w)}" height="${n(h)}" fill="${color(e.head, pal)}"/>` : "";
      rows.forEach((r, i) => {
        let x = e.x;
        for(let j = 0; j < cols; j++){
          const w = e.w * f[j] / sum;
          if(r[j]) out += text({...e, x: x + .2, y: e.y + i * h, w: Math.max(.1, w - .4), h, b: i === 0, fill: null, pad: 0}, pal,
                               fill(r[j], values), "display:flex;align-items:center;");
          x += w;
        }
        out += `<line x1="${n(e.x)}" y1="${n(e.y + (i + 1) * h)}" x2="${n(e.x + e.w)}" y2="${n(e.y + (i + 1) * h)}" stroke="${color("line", pal)}" stroke-width="1"/>`;
      });
      return out;
    }
    if(e.t === "logo"){
      const dark = lum(o.bg) < 128, L = o.logos || {};
      const src = e.mark ? L[dark ? "mark_dark" : "mark_light"] : dark ? L.dark || L.light : L.light || L.dark;
      if(!src) return "";
      const back = e.fill ? color(e.fill, pal) : e.mark ? "" : dark && !L.dark ? "#FFFFFF" : !dark && !L.light ? "#1B1F24" : "";
      const p = back ? Math.min(e.w, e.h) * .12 : 0;
      return (back ? `<rect ${box} rx="${n(Math.min(e.w, e.h) * .12)}" fill="${back}"/>` : "") +
        `<image x="${n(e.x + p)}" y="${n(e.y + p)}" width="${n(Math.max(.01, e.w - p * 2))}" height="${n(Math.max(.01, e.h - p * 2))}" ` +
        `href="${src}" opacity="${(e.op == null ? 100 : e.op) / 100}" preserveAspectRatio="xMidYMid meet"/>`;
    }
    return "";
  }

  /* size: [폭, 높이] cm · pal: 색 다섯 · logos: {light, dark} 주소 */
  function svg(slide, o){
    const pal = o.pal, bg = (pal[slide.bg || "bg"] || (slide.bg || "").replace("#", "") || "FFFFFF");
    const opt = {...o, bg, values: o.values || demo(o.label)};
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${n(o.size[0])} ${n(o.size[1])}" preserveAspectRatio="xMidYMid meet">` +
      `${o.clear ? "" : `<rect width="100%" height="100%" fill="#${bg}"/>`}${(slide.els || []).map(e => el(e, opt)).join("")}</svg>`;
  }
  return {svg, el, tagName, sample, date, demo, fill, lum, esc, K, PT};
})();
