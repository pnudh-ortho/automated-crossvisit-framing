/**
 * PPT Template Hub — 구글 드라이브 보관함.
 *
 *   접수/  앱에서 보낸 템플릿이 쌓인다. 우리만 본다.
 *   공개/  확인한 파일을 여기로 옮기면 웹페이지와 앱에 나타난다.
 *
 * 처음 한 번 setup() 을 실행한 뒤 웹 앱으로 배포한다 (README.md).
 */
const ROOT = 'CRoCs Template Hub';
const MAX_BYTES = 1024 * 1024;          // 문서 하나 1 MB — 사진이 없으므로 넉넉하다
const PER_HOUR = 40;                     // 한 시간에 받는 수

function setup() {
  const p = PropertiesService.getScriptProperties();
  const root = folder_(DriveApp.getRootFolder(), ROOT);
  p.setProperty('IN', folder_(root, '접수').getId());
  p.setProperty('OUT', folder_(root, '공개').getId());
  Logger.log(root.getUrl());
}

function folder_(parent, name) {
  const it = parent.getFoldersByName(name);
  return it.hasNext() ? it.next() : parent.createFolder(name);
}
function box_(key) { return DriveApp.getFolderById(PropertiesService.getScriptProperties().getProperty(key)); }
function json_(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }

function doGet(e) {
  const q = (e && e.parameter) || {};
  try {
    if (q.api === 'list') return json_({ok: true, items: list_()});
    if (q.api === 'get') return json_({ok: true, doc: get(q.id)});
  } catch (err) { return json_({ok: false, error: String(err.message || err)}); }
  const page = HtmlService.createTemplateFromFile('Page');
  return page.evaluate().setTitle('PPT Template Hub · CRoCs').addMetaTag('viewport', 'width=device-width, initial-scale=1');
}

/** 공개 폴더의 목록. 드라이브를 매번 훑지 않게 5분 동안 기억한다. */
function list_() {
  const c = CacheService.getScriptCache(), hit = c.get('list');
  if (hit) return JSON.parse(hit);
  const out = [], it = box_('OUT').getFiles();
  while (it.hasNext() && out.length < 300) {
    const f = it.next();
    if (!/\.json$/i.test(f.getName())) continue;
    try {
      const j = JSON.parse(f.getBlob().getDataAsString('UTF-8')), d = j.doc;
      const v = (d.slides || []).find(s => s.use === 'visit') || d.slides[0];
      out.push({id: f.getId(), name: d.name, by: j.by || '', ratio: d.ratio || '16:9', size: d.size || null, pages: d.slides.length,
                theme: d.theme || 'white', colors: d.colors || {}, label: d.label || {}, cover: v, at: f.getLastUpdated().getTime()});
    } catch (err) { console.warn(f.getName(), err); }
  }
  out.sort((a, b) => b.at - a.at);
  const s = JSON.stringify(out);
  if (s.length < 95000) c.put('list', s, 300);
  return out;
}

/** 공개 폴더 안의 파일만 내준다 — 접수된 것은 번호를 알아도 못 받는다. */
function get(id) {
  const f = DriveApp.getFileById(String(id)), out = box_('OUT').getId(), ps = f.getParents();
  let ok = false;
  while (ps.hasNext()) if (ps.next().getId() === out) ok = true;
  if (!ok) throw new Error('없는 템플릿입니다');
  return JSON.parse(f.getBlob().getDataAsString('UTF-8')).doc;
}
function pageList() { return list_(); }

/** 접수. 앱이 보낸 {crocs, doc, by} 를 그대로 파일로 둔다. */
function doPost(e) {
  const lock = LockService.getScriptLock();
  try {
    lock.waitLock(8000);
    const body = e.postData.contents;
    if (body.length > MAX_BYTES) throw new Error('파일이 너무 큽니다');
    const j = JSON.parse(body), d = j.doc;
    if (j.crocs !== 'template' || !d || !d.name || !Array.isArray(d.slides) || !d.slides.length) throw new Error('템플릿이 아닙니다');
    const c = CacheService.getScriptCache(), n = +(c.get('n') || 0);
    if (n >= PER_HOUR) throw new Error('잠시 뒤 다시 보내 주세요');
    c.put('n', String(n + 1), 3600);
    const clean = {crocs: 'template', by: String(j.by || '').slice(0, 40), doc: d};
    const stamp = Utilities.formatDate(new Date(), 'Asia/Seoul', 'yyMMdd_HHmm');
    const name = `${stamp}_${String(d.name).replace(/[\\/:*?"<>|]/g, ' ').slice(0, 40)}.json`;
    box_('IN').createFile(name, JSON.stringify(clean, null, 1), 'application/json');
    return json_({ok: true});
  } catch (err) {
    return json_({ok: false, error: String(err.message || err)});
  } finally { lock.releaseLock(); }
}
