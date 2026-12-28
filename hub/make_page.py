"""Page.html 을 만든다 — 웹페이지도 앱과 같은 slide.js 로 그린다.   python hub/make_page.py"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "webapp" / "backend"))
import hub_layouts as L  # noqa: E402

PHOTOS = "https://raw.githubusercontent.com/pnudh-ortho/automated-crossvisit-framing/main/webapp/frontend/hub/"
slide = (HERE.parent / "webapp" / "frontend" / "slide.js").read_text(encoding="utf-8").replace("/static/hub/", PHOTOS)
html = f"""<!doctype html><html lang="ko"><head><base target="_top"><meta charset="utf-8"><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f8f8f6;color:#0a0a0a;font:15px/1.5 Pretendard,"Malgun Gothic","Apple SD Gothic Neo",sans-serif;letter-spacing:-.01em}}
.w{{max-width:1560px;margin:0 auto;padding:44px 40px 70px}}h1{{font-size:36px;letter-spacing:-.035em;margin:0 0 22px;line-height:1.2}}button{{font:inherit;cursor:pointer;background:none;border:0;padding:0;color:inherit;text-align:left}}
.bar{{display:flex;gap:8px;flex-wrap:wrap;padding-bottom:18px;border-bottom:1px solid #e3e3df;margin-bottom:26px}}.bar button{{height:36px;padding:0 16px;border-radius:999px;border:1px solid #e3e3df;background:#fff}}.bar .on{{background:#0a0a0a;color:#fff;border-color:#0a0a0a;font-weight:600}}.bar input{{margin-left:auto;height:36px;width:260px;border:1px solid #e3e3df;border-radius:999px;padding:0 16px;font:inherit}}
.g{{display:grid;grid-template-columns:repeat(auto-fill,minmax(310px,1fr));gap:32px 24px}}.t{{aspect-ratio:4/3;border-radius:16px;overflow:hidden;border:1px solid #e3e3df;background:#e9e8e4;display:grid;place-items:center}}.t svg{{display:block;width:100%}}.n{{display:flex;font-weight:650;margin-top:11px}}.n span{{margin-left:auto;font-weight:400;color:#64676b;font-size:14px}}
.d{{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:18px;margin-top:20px}}.d div{{border:1px solid #e3e3df;border-radius:12px;overflow:hidden}}.d svg{{display:block}}.d div{{cursor:zoom-in}}dialog{{border:0;border-radius:14px;padding:0;max-width:none;max-height:none;overflow:hidden;cursor:zoom-out}}dialog::backdrop{{background:#000a}}dialog svg{{display:block;width:100%;height:auto}}.b{{display:inline-flex;height:40px;align-items:center;padding:0 20px;border-radius:999px;background:#0a0a0a;color:#fff;font-weight:600;margin:0 8px 0 0}}.b.o{{background:#fff;color:#0a0a0a;border:1px solid #d5d6d1}}@media(max-width:700px){{.w{{padding:26px 16px}}.d{{grid-template-columns:1fr}}}}
</style></head><body><div class="w" id="w"></div><dialog id="z"></dialog><script>{slide}</script><script>
const T={json.dumps(L.THEMES)}, S={json.dumps(L.SLIDE_CM)}, W=document.getElementById("w"), e=CrocsSlide.esc; let L=[], F="", Q="";
const pic=(s,d)=>CrocsSlide.svg(s,{{size:d.size||S[d.ratio],pal:{{...(T[d.theme]||T.white),...d.colors}},label:d.label,logos:{{}}}});
function home(){{ const l=L.filter(d=>(!F||d.ratio===F)&&(d.name+d.by).toLowerCase().includes(Q));
 W.innerHTML=`<h1>PPT Template Hub</h1><div class="bar">${{[["","전체"],["16:9","16:9"],["4:3","4:3"]].map(([k,t])=>`<button data-f="${{k}}" class="${{k===F?"on":""}}">${{t}}</button>`).join("")}}<input placeholder="검색" value="${{e(Q)}}"></div><div class="g">${{l.map(d=>`<button data-id="${{e(d.id)}}"><div class="t">${{pic(d.cover,d)}}</div><div class="n">${{e(d.name)}}<span>${{e(d.by)}}</span></div></button>`).join("")||"없음"}}</div>`;
 W.querySelector("input").onchange=x=>{{Q=x.target.value.trim().toLowerCase();home();}}; }}
function show(id,doc){{ const d=L.find(x=>x.id===id); W.innerHTML=`<h1>${{e(d.name)}}</h1><button class="b" data-dl>다운로드</button><button class="b o" data-home>목록</button><div class="d">${{doc.slides.map(s=>`<div>${{pic(s,{{...d,...doc,ratio:doc.ratio||"16:9"}})}}</div>`).join("")}}</div>`; W.querySelector("[data-dl]").onclick=()=>{{const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify({{crocs:"template",by:d.by,doc}},null,1)],{{type:"application/json"}}));a.download=d.name+".crocs.json";a.click();}}; }}
const Z=document.getElementById("z"); let P=[],I=0; const big=()=>{{const s=P[I].viewBox.baseVal;Z.style.width=`min(94vw,calc(92vh * ${{s.width/s.height}}))`;Z.innerHTML=P[I].outerHTML;}};
Z.onclick=()=>Z.close(); Z.onkeydown=x=>{{const n={{ArrowRight:1,ArrowLeft:-1}}[x.key];if(n){{I=(I+n+P.length)%P.length;big();}}}};
W.onclick=x=>{{ const t=x.target.closest(".d div"); if(t){{P=[...W.querySelectorAll(".d div>svg")];I=P.indexOf(t.firstElementChild);big();Z.showModal();return;}} const b=x.target.closest("button"); if(!b)return; if("f" in b.dataset){{F=b.dataset.f;home();}} else if("home" in b.dataset)home(); else if(b.dataset.id)google.script.run.withSuccessHandler(d=>show(b.dataset.id,d)).get(b.dataset.id); }};
google.script.run.withSuccessHandler(l=>{{L=l;home();}}).withFailureHandler(x=>W.textContent=x.message).pageList();
</script></body></html>"""
(HERE / "Page.html").write_text(html, encoding="utf-8")
print("Page.html", len(html) // 1024, "KB")
