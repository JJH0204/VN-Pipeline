// VFX 탭: pixelfx 도트 이펙트 고르기 → GIF 미리보기 → 색 바꾸기 → 시트(PNG+JSON) 내보내기 (studio/vfx.py)
import { h, refs, lsGet, lsSet, debounce } from '../util.js';
import { toast, withBusy, emptyState, spinner } from '../ui.js';
import { api } from '../api.js';
import { store, on } from '../store.js';

const SEL_KEY = 'vn.vfx.sel';
// 색 바꾸기 빠른 선택: 어두운 색 → 밝은 색 (이펙트의 palette 옵션을 통째로 바꾼다)
const RAMPS = [
  ['불', ['#4a1712', '#8a1f17', '#c9281f', '#f2561d', '#ff8a2a', '#ffc23d', '#ffe26b', '#fff3a6', '#ffffff']],
  ['얼음', ['#0b1a33', '#123a66', '#1f6aa5', '#3aa0d8', '#6fd0f0', '#a8ecf8', '#d8faff', '#ffffff']],
  ['독', ['#12200a', '#24420f', '#3d6b14', '#5f9a1c', '#8cc83a', '#bce86a', '#e4f9a8', '#ffffff']],
  ['신성', ['#3e3018', '#7a5c22', '#b8892e', '#e0b84a', '#f5dc84', '#fff2c2', '#ffffff']],
  ['어둠', ['#0a0612', '#1d1030', '#3a1d5c', '#5e2f8f', '#8a4fc0', '#b98ae0', '#e2ccf6']],
  ['피', ['#2a080a', '#5e1216', '#a81c20', '#d8443a', '#f08a6a', '#ffd0c0']],
];

export function createVfxView() {
  let $ = null;
  let effects = [];
  let cat = '';
  let sel = null;
  let palette = null; // null = 이펙트 원래 색

  const cats = () => [...new Set(effects.map((e) => e.id.split('/')[0]))].sort();

  function renderList() {
    const q = $.search.value.trim().toLowerCase();
    const list = effects.filter((e) => (!cat || e.id.startsWith(cat + '/'))
      && (!q || [e.id, e.name, e.desc, ...(e.tags || [])].join(' ').toLowerCase().includes(q)));
    $.count.textContent = `${list.length}개`;
    $.list.replaceChildren(...list.slice(0, 300).map((e) => {
      const b = h('button', { type: 'button', class: `vfx-item${sel && sel.id === e.id ? ' active' : ''}`, 'data-id': e.id, title: e.desc || '' },
        h('span', { class: 'vfx-item-name' }, e.name || e.id),
        h('span', { class: 'vfx-item-sub' }, `${e.id} · ${e.loop ? '반복' : '한 번'} ${e.duration}초 · ${(e.size || []).join('×')}`));
      b.addEventListener('click', () => select(e));
      return b;
    }));
    if (!list.length) $.list.append(emptyState({ icon: '✦', title: '맞는 이펙트가 없습니다', text: '검색어나 분류를 바꿔 보세요.' }));
  }

  function renderCats() {
    const seg = h('div', { class: 'seg seg-sm vfx-cats' });
    for (const c of ['', ...cats()]) {
      const b = h('button', { type: 'button', class: `seg-btn${cat === c ? ' active' : ''}` }, c || '전체');
      b.addEventListener('click', () => { cat = c; renderCats(); renderList(); });
      seg.append(b);
    }
    $.cats.replaceChildren(seg);
  }

  function swatches(cols) {
    return h('div', { class: 'vfx-swatches' }, ...(cols || []).map((c) => h('span', { class: 'vfx-swatch', style: `background:${c}`, title: c })));
  }

  function renderPalette() {
    const base = sel && sel.palette;
    $.palBox.hidden = !base;
    if (!base) return;
    $.palNow.replaceChildren(swatches(palette || base));
    $.palInput.value = (palette || base).join(', ');
    const seg = h('div', { class: 'chips' });
    const mk = (label, cols) => {
      const b = h('button', { type: 'button', class: `chip chip-sm${JSON.stringify(palette) === JSON.stringify(cols) ? ' active' : ''}` }, label);
      b.addEventListener('click', () => { palette = cols; renderPalette(); preview(); });
      seg.append(b);
    };
    mk('원래 색', null);
    for (const [label, cols] of RAMPS) mk(label, cols);
    $.palPresets.replaceChildren(seg);
  }

  async function preview() {
    if (!sel) return;
    const id = sel.id;
    $.stage.replaceChildren(spinner('미리보기를 만드는 중… (몇 초)'));
    try {
      const r = await api('/api/vfx/preview', { method: 'POST', body: { id, palette }, timeout: 150000 });
      if (!sel || sel.id !== id) return;
      const src = r.gif || r.contact;
      $.stage.replaceChildren(src ? h('img', { class: 'vfx-anim', src: `${src}?t=${Date.now()}`, alt: `${sel.name} 미리보기` }) : '');
      $.gifNote.hidden = !!r.gif;
    } catch (e) {
      $.stage.replaceChildren(h('div', { class: 'grid-error' }, e.message || '미리보기를 만들지 못했습니다'));
    }
  }

  function select(e) {
    sel = e;
    palette = null;
    lsSet(SEL_KEY, e.id);
    $.detail.hidden = false;
    $.empty.hidden = true;
    $.title.textContent = e.name || e.id;
    $.desc.textContent = e.desc || '';
    $.meta.textContent = `${e.id} · ${e.loop ? '반복' : '한 번'} ${e.duration}초 · 칸 ${(e.size || []).join('×')}px`;
    $.result.replaceChildren();
    for (const b of $.list.querySelectorAll('.vfx-item')) b.classList.toggle('active', b.dataset.id === e.id);
    renderPalette();
    preview();
  }

  async function exportSheet() {
    if (!sel) return;
    try {
      const r = await api('/api/vfx/export', { method: 'POST', body: { id: sel.id, palette, project: store.project || null }, timeout: 300000 });
      const bad = (r.sheets || []).filter((s) => !s.valid);
      $.result.replaceChildren(
        h('div', { class: 'field-note' }, `저장 위치: output/${r.folder}/ ${r.profile ? `(게임 '${r.profile}' 팔레트로 맞춤)` : '(색 그대로, 알파 1비트)'}`),
        h('div', { class: 'chips' }, ...(r.files || []).map((f) => h('a', { class: 'chip chip-sm', href: f.url, target: '_blank', rel: 'noopener' }, f.name))),
        bad.length ? h('div', { class: 'field-note warn-text' }, `검수 경고: ${bad.map((s) => s.errors.join(', ')).join(' / ')}`) : null);
      toast(`시트를 내보냈습니다: output/${r.folder}/`, 'success');
    } catch {
      /* api()가 오류를 알림 */
    }
  }

  function mount(el) {
    el.innerHTML = `
      <div class="gen-layout">
        <section class="panel gen-form">
          <div class="panel-head">
            <h2 class="panel-title">도트 이펙트 (VFX)</h2>
            <span class="muted small" data-ref="count"></span>
          </div>
          <p class="panel-sub">pixelfx(MIT, 크레딧 표기 필요)의 코드로 그린 도트 이펙트입니다. 고르면 움직임을 미리 보고, 색을 바꿔 게임 엔진용 시트(PNG+JSON)로 내보냅니다. 생성 엔진(ComfyUI)은 쓰지 않습니다.</p>
          <input type="search" class="input" data-ref="search" placeholder="검색: fire, slash, heal, 폭발 대신 영어로…" spellcheck="false">
          <div data-ref="cats"></div>
          <div class="vfx-list" data-ref="list"></div>
        </section>
        <div class="gen-side">
          <section class="panel">
            <div data-ref="empty">${''}</div>
            <div data-ref="detail" hidden>
              <div class="panel-head"><h3 class="panel-title" data-ref="title"></h3></div>
              <div class="field-note" data-ref="meta"></div>
              <p class="panel-sub" data-ref="desc"></p>
              <div class="vfx-stage checker" data-ref="stage"></div>
              <div class="field-note" data-ref="gifNote" hidden>움직이는 미리보기(GIF)에는 ffmpeg가 필요합니다(envs/bin/ffmpeg). 지금은 프레임 모음으로 보여 줍니다.</div>
              <div class="field" data-ref="palBox" hidden>
                <div class="field-label"><span class="label">색 바꾸기</span></div>
                <div data-ref="palNow"></div>
                <div data-ref="palPresets"></div>
                <input type="text" class="input" data-ref="palInput" spellcheck="false" aria-label="색 목록 (#rrggbb, 어두운 색부터)">
                <div class="field-note">어두운 색 → 밝은 색 순서의 #rrggbb 목록. 고친 뒤 [미리보기]를 누르세요.</div>
              </div>
              <div class="submit-bar">
                <div class="submit-info"><div class="field-note">게임을 고르면 output/&lt;게임&gt;/vfx/ 에, 도트 게임이면 그 팔레트로 맞춰 저장합니다.</div></div>
                <button type="button" class="btn btn-ghost" data-ref="previewBtn">미리보기</button>
                <button type="button" class="btn btn-primary" data-ref="exportBtn">시트 내보내기</button>
              </div>
              <div data-ref="result"></div>
            </div>
          </section>
        </div>
      </div>`;
    $ = refs(el);
    $.empty.replaceChildren(emptyState({ icon: '✦', title: '왼쪽에서 이펙트를 고르세요', text: '불·얼음·번개·타격·회복 등 250여 종이 있습니다.' }));
    $.search.addEventListener('input', debounce(renderList, 150));
    $.previewBtn.addEventListener('click', () => {
      const cols = $.palInput.value.split(/[\s,]+/).filter(Boolean);
      if (sel && sel.palette && cols.length && cols.join(',') !== (palette || sel.palette).join(',')) palette = cols;
      withBusy($.previewBtn, async () => { renderPalette(); await preview(); });
    });
    $.exportBtn.addEventListener('click', () => withBusy($.exportBtn, exportSheet));
    $.list.replaceChildren(spinner('이펙트 목록을 읽는 중…'));
    api('/api/vfx', { silent: true, timeout: 120000 }).then((r) => {
      effects = r.effects || [];
      if (!r.available) {
        $.list.replaceChildren(emptyState({ icon: '!', title: 'pixelfx가 설치되어 있지 않습니다', text: r.error || '' }));
        return;
      }
      renderCats();
      renderList();
      const last = effects.find((e) => e.id === lsGet(SEL_KEY, ''));
      if (last) select(last);
    }).catch((e) => { $.list.replaceChildren(h('div', { class: 'grid-error' }, e.message || '목록을 불러오지 못했습니다')); });
    on('project', () => { if ($) $.result.replaceChildren(); });
  }

  return { id: 'vfx', title: 'VFX', mount, show() {}, hide() {}, isDirty: () => false };
}
