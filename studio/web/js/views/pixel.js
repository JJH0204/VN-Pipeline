// 도트 탭: (1) 풀 도트 게임 리소스 워크플로(프로필·디자인 잠금·후처리·검수·레시피·pixelfx·목업·출처) + (2) 단일 도트 생성
import { h, refs, lsGet, lsSet, debounce, sizeWH } from '../util.js';
import { tipIcon, helpLink, toast, guardButton, withBusy } from '../ui.js';
import { on, submitJob, engineBlockReason, projectFolder } from '../store.js';
import { presetSelect, sizePicker, seedInput, countStepper, jobMonitor, galleryGrid, stylePicker } from '../components.js';
import { etaText } from '../eta.js';
import { isPhone } from '../mobile.js';
import { api } from '../api.js';

const OPTS_KEY = 'vn.pixel.opts';
const NAME_RE = /^[0-9A-Za-z가-힣_-]{1,40}$/;
const SUBJECTS = [
  ['character', '캐릭터', 'portrait', '전신 캐릭터 스프라이트 (투명 배경)'],
  ['object', '아이템·오브젝트', 'square', '아이템·소품·타일 하나 (투명 배경)'],
  ['scene', '배경·장면', 'wide', '인물 없는 도트 배경 (불투명)'],
];
const WIDTHS = [32, 48, 64, 96, 128, 192, 256];
const COLORS = [8, 16, 24, 32, 64];
const DITHERS = [
  ['none', '없음 (깔끔)'],
  ['bayer-2', '바이엘 2×2 (잔 격자)'],
  ['bayer-4', '바이엘 4×4 (레트로)'],
  ['floyd-steinberg', '플로이드-스타인버그 (부드러운 점묘)'],
];

/** 단일 선택 버튼 묶음 */
export function segPicker({ items, value, onChange, label }) {
  const el = h('div', { class: 'seg', role: 'group', 'aria-label': label || '' });
  let cur = value;
  const btns = items.map(([v, text, tip]) => {
    const b = h('button', { type: 'button', class: 'seg-btn', 'data-v': String(v) }, text);
    if (tip) b.title = tip;
    b.addEventListener('click', () => {
      if (b.disabled) return;
      set(v);
      if (onChange) onChange(v);
    });
    el.append(b);
    return [v, b];
  });
  function set(v) {
    cur = items.some(([x]) => x === v) ? v : items[0][0];
    for (const [x, b] of btns) {
      b.classList.toggle('active', x === cur);
      b.setAttribute('aria-pressed', x === cur ? 'true' : 'false');
    }
  }
  set(value);
  return { el, get: () => cur, set };
}

/** 스위치 하나 (qualityToggles와 같은 모양) */
export function switchToggle({ id, label, value, onChange }) {
  const input = h('input', { type: 'checkbox', role: 'switch', id });
  input.checked = !!value;
  const el = h('label', { class: 'switch', for: id },
    input,
    h('span', { class: 'switch-track', 'aria-hidden': 'true' }, h('span', { class: 'switch-thumb' })),
    h('span', { class: 'switch-label' }, label));
  input.addEventListener('change', () => { if (onChange) onChange(input.checked); });
  return {
    el,
    get: () => input.checked,
    set: (v) => { input.checked = !!v; },
    disable: (d) => { input.disabled = !!d; el.classList.toggle('is-disabled', !!d); },
  };
}

export function createPixelView() {
  let $ = null;
  let modePicker;
  let preset;
  let size;
  let seed;
  let count;
  let subject;
  let width;
  let colors;
  let transparent;
  let monitor;
  let results;
  let guard;
  let visible = false;
  let stale = false;
  let sizeTouched = false;
  let gameState = null;

  function buildSpec() {
    const subj = subject.get();
    return {
      mode: 'pixel',
      prompt: $.prompt.value.trim(),
      negative: $.negative.value.trim(),
      name: $.name.value.trim() || 'pixel',
      preset: preset.get() || null,
      size: size.get(),
      count: count.get(),
      seed: seed.get(),
      hires: false,
      face: false,
      hands: false,
      pixel: {
        subject: subj,
        width: width.get(),
        colors: colors.get(),
        dither: $.dither.value,
        transparent: subj !== 'scene' && transparent.get(),
      },
    };
  }
  function persist() {
    lsSet(OPTS_KEY, {
      tabMode: modePicker ? modePicker.get() : 'game',
      preset: preset.get(), size: size.get(), count: count.get(), prompt: $.prompt.value, name: $.name.value,
      negative: $.negative.value, subject: subject.get(), width: width.get(), colors: colors.get(),
      dither: $.dither.value, transparent: transparent.get(), sizeTouched,
    });
  }
  const persistLater = debounce(persist, 400);
  function refresh() {
    if (!$) return;
    const isGame = modePicker && modePicker.get() === 'game';
    $.gameWrap.hidden = !isGame;
    $.singleWrap.hidden = isGame;
    const spec = buildSpec();
    $.eta.textContent = etaText(spec);
    const [w, h0] = sizeWH(spec.size, 'pixel');
    const scene = spec.pixel.subject === 'scene';
    if (spec.pixel.transparent) {
      $.widthLabel.textContent = '도트 크기 (대상의 긴 변 픽셀)';
      $.pxNote.textContent = `결과: 대상에 맞춰 자른 뒤 긴 변 ${spec.pixel.width}픽셀 (예: 세로로 긴 캐릭터면 높이 ${spec.pixel.width}), ${spec.pixel.colors}색`;
    } else {
      const pw = Math.min(spec.pixel.width, w);
      const ph = Math.max(1, Math.round((h0 * pw) / w));
      $.widthLabel.textContent = '도트 크기 (가로 픽셀)';
      $.pxNote.textContent = `결과: ${pw}×${ph} 픽셀 (생성 ${w}×${h0}을 ${Math.round(w / pw)}분의 1로 축소), ${spec.pixel.colors}색`;
    }
    transparent.disable(scene);
    $.transNote.textContent = scene ? '배경·장면은 투명 배경을 쓰지 않습니다.' : '배경을 지우고 가장자리를 1비트(완전 투명/완전 불투명)로 자릅니다.';
  }
  function changed() { persist(); refresh(); }
  function validName() {
    const v = $.name.value.trim();
    const ok = !v || NAME_RE.test(v);
    $.name.classList.toggle('invalid', !ok);
    $.nameNote.textContent = ok
      ? `저장 위치: output/pixel/${v || 'pixel'}_<크기>_seed<시드>_00001_.png`
      : '영문·숫자·한글·-·_ 만 쓸 수 있습니다. 다른 문자는 _로 바뀌어 저장됩니다.';
    return ok;
  }

  async function submit() {
    if (!$.prompt.value.trim()) {
      toast('만들 대상을 입력하세요. 예: red potion, glass bottle', 'warn');
      $.prompt.focus();
      return;
    }
    if (!seed.isValid()) {
      toast('시드는 0~4294967295 사이의 정수여야 합니다.', 'warn');
      seed.input.focus();
      return;
    }
    const reason = engineBlockReason();
    if (reason) {
      toast(reason, 'warn');
      return;
    }
    persist();
    const job = await withBusy($.submit, () => submitJob(buildSpec()));
    if (job && isPhone()) $.monitorSlot.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  // ======================= 게임 리소스 워크플로 (프로필·잠금·후처리·검수·이펙트·미리보기) =======================
  async function loadGameOverview(profileId = 'apostate') {
    if (!$) return;
    try {
      const data = await api(`/api/game/overview?profile=${encodeURIComponent(profileId)}`);
      gameState = data;
      renderGamePanel(data);
    } catch (e) {
      console.error(e);
    }
  }

  function renderCharDetail() {
    if (!gameState || !gameState.profile) return;
    const prof = gameState.profile;
    const cid = $.gChar.value;
    const ch = (prof.characters || {})[cid];
    if (!ch) return;
    $.gSeed.value = (ch.design_lock && ch.design_lock.seed) || 2001;
    $.gHeight.value = ch.height || 48;
    $.gCell.value = (ch.cell || [64, 64]).join('x');
    $.gPivot.value = (ch.pivot || [32, 56]).join(',');
    $.gOutline.value = ch.outline || '08080a';
    $.gOutName.value = `${cid}_${$.gView.value}.png`;
    const locks = (ch.design_lock && ch.design_lock.must_keep) || [];
    const attachKeys = Object.keys((ch.attach && ch.attach.down) || {});
    $.gCharMeta.innerHTML = `
      <div><b>규격:</b> 키 ${ch.height}px (${ch.heads || '-'}등신) · 칸 ${(ch.cell || []).join('×')} · 피벗 (${(ch.pivot || []).join(', ')}) · 테두리 <code>#${ch.outline || '-'}</code> · 부유 ${ch.hover || 0}px${attachKeys.length ? ` · 부착점: <code>${attachKeys.join(', ')}</code>` : ''}</div>
      <div style="margin-top:4px"><b>디자인 잠금 (절대 바뀌면 안 되는 특징):</b></div>
      <ul style="margin:4px 0 0 18px;padding:0;font-size:12px">${locks.map((x) => `<li>${x}</li>`).join('')}</ul>`;
  }

  function renderGameOutputs(items, docs) {
    $.gOutputs.replaceChildren();
    if (!items || !items.length) {
      $.gOutputs.append(h('div', { class: 'field-note' }, '아직 생성된 게임 리소스 시트·미리보기가 없습니다. 왼쪽에서 레시피 실행, 이펙트 렌더, 또는 스프라이트 후처리를 실행해 보세요.'));
      return;
    }
    for (const it of items.slice(0, 20)) {
      const card = h('div', { style: 'border:1px solid var(--border);border-radius:8px;padding:8px;margin-bottom:8px;background:var(--bg-elev)' },
        h('div', { style: 'display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px' },
          h('strong', { style: 'font-size:13px' }, it.name),
          h('span', { style: 'display:flex;gap:6px;font-size:12px' },
            h('a', { href: it.url, target: '_blank', rel: 'noopener' }, 'PNG 열기'),
            it.json_url ? h('a', { href: it.json_url, target: '_blank', rel: 'noopener' }, 'Unity JSON') : '',
            h('button', {
              type: 'button', class: 'btn btn-sm btn-ghost',
              onclick: () => { $.gSpriteImg.value = it.rel; $.gValPath.value = it.rel; toast(`경로 선택됨: ${it.rel}`); },
            }, '입력으로 쓰기'))),
        h('img', {
          src: `${it.url}?t=${Math.floor(it.mtime)}`,
          alt: it.name,
          loading: 'lazy',
          style: 'max-width:100%;max-height:220px;image-rendering:pixelated;border-radius:4px;background:#22242b;display:block',
        }));
      $.gOutputs.append(card);
    }
    if (docs && (docs['PROVENANCE.md'] || docs['CREDITS.md'])) {
      const links = h('div', { style: 'margin-top:8px;font-size:12px;display:flex;gap:12px' });
      if (docs['PROVENANCE.md']) links.append(h('a', { href: docs['PROVENANCE.md'].url, target: '_blank' }, '📄 PROVENANCE.md 열기'));
      if (docs['CREDITS.md']) links.append(h('a', { href: docs['CREDITS.md'].url, target: '_blank' }, '📄 CREDITS.md 열기'));
      $.gOutputs.prepend(links);
    }
  }

  function renderGamePanel(data) {
    const prof = data.profile;
    $.gProfile.replaceChildren(...(data.profiles || []).map((p) => h('option', { value: p.id }, `${p.name} (${p.id})`)));
    $.gProfile.value = prof.id;

    $.gSummary.innerHTML = `
      <div><b>톤:</b> ${prof.tone || '-'} · <b>기준 해상도:</b> ${(prof.resolution || []).join('×')} · <b>PPU:</b> ${prof.ppu} · <b>시점:</b> ${prof.view} · <b>알파:</b> ${prof.alpha}</div>
      <div><b>빛 규칙:</b> ${(prof.light && prof.light.rule) || '-'}</div>
      <div><b>테두리 규칙:</b> ${(prof.outline && prof.outline.rule) || '-'}</div>`;

    // 팔레트 스와치
    $.gPalette.replaceChildren();
    for (const c of prof.palette || []) {
      $.gPalette.append(h('span', {
        title: `${c.name} (#${c.hex})`,
        style: `display:inline-block;width:18px;height:18px;background:#${c.hex};border:1px solid rgba(255,255,255,0.2);border-radius:3px`,
      }));
    }

    // 하지 말 것 (Do Not)
    $.gDoNot.innerHTML = (prof.do_not || []).map((d) => `<li><b>금지:</b> ${d.dont} → <span>${d.instead}</span></li>`).join('');

    // 도구 상태 및 라이선스
    const t = data.tools || {};
    $.gTools.textContent = `도구 상태: PixelOE ${t.pixeloe_ready ? '✅' : '❌'} · pixelfx ${t.pixelfx_ready ? '✅' : '❌'} (${t.pixelfx || '-'}) · Node ${t.node_ready ? '✅' : '❌'} (${t.node || '-'}) | 라이선스: WAI v17 ✅ 상업 가능 · SakuLike ILXL ⚠️ 회색지대(기록) · xinsir OpenPose ✅ Apache-2.0 · NoobAI/noob_openpose ❌ 상업 금지(자동 차단)`;

    // 캐릭터 선택
    const chars = Object.entries(prof.characters || {});
    const prevChar = $.gChar.value;
    $.gChar.replaceChildren(...chars.map(([id, c]) => h('option', { value: id }, `${c.name} (${id})`)));
    if (prevChar && prof.characters[prevChar]) $.gChar.value = prevChar;
    renderCharDetail();

    // 이펙트 선택
    $.gFxSelect.replaceChildren(
      h('option', { value: 'all' }, `전체 이펙트 (${(data.fx_sources || []).length}종)`),
      ...(data.fx_sources || []).map((n) => h('option', { value: n }, n)),
    );

    if (!$.gValPath.value) $.gValPath.value = `game/${prof.id}`;
    renderGameOutputs(data.outputs, data.docs);
  }

  function mount(el) {
    el.innerHTML = `
      <div style="margin-bottom:12px;display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px">
        <div data-ref="modeSlot"></div>
        <div class="panel-tools">${helpLink('pixel', '? 도트·게임 리소스 도움말')}</div>
      </div>

      <div data-ref="gameWrap">
        <div class="gen-layout">
          <div class="panel gen-form">
            <div class="panel-head">
              <h2 class="panel-title">풀 도트 게임 리소스 파이프라인</h2>
            </div>
            <p class="panel-sub">게임 아트 프로필(해상도·PPU·32색 마스터 팔레트·테두리·부착점·금지 규칙)을 기준으로 <b>디자인 잠금 → 부위 조립 레시피/후처리 → Unity 시트(PNG+JSON) 검수 → pixelfx 이펙트 → 1x/3x 대조 시트·목업·출처</b>까지 한 화면에서 실행합니다.</p>

            <div class="field">
              <div class="field-label"><label for="g-profile">게임 프로필</label></div>
              <select id="g-profile" class="select" data-ref="gProfile"></select>
              <div class="field-note" data-ref="gSummary" style="margin-top:6px;line-height:1.5"></div>
            </div>

            <div class="field">
              <div class="field-label"><span class="label">마스터 팔레트 (고정 색만 허용, 프레임별 양자화 금지)</span></div>
              <div data-ref="gPalette" style="display:flex;flex-wrap:wrap;gap:4px"></div>
              <div class="field-note" data-ref="gTools" style="margin-top:4px"></div>
            </div>

            <details class="fold">
              <summary>하지 말 것 (귀엽거나 우습게 읽히는 요소 14가지 · 느와르 규칙)</summary>
              <div class="fold-body">
                <ul data-ref="gDoNot" style="margin:0;padding-left:18px;font-size:12px;line-height:1.6"></ul>
              </div>
            </details>

            <hr style="border:none;border-top:1px solid var(--border);margin:14px 0">

            <div class="field">
              <div class="field-label"><label for="g-char">1단계: 캐릭터 선택 · 디자인 잠금 · 부위 조립 레시피</label></div>
              <div class="grid-2">
                <select id="g-char" class="select" data-ref="gChar"></select>
                <input type="number" class="input" data-ref="gSeed" placeholder="시드 (예: 2001)" title="디자인 잠금 시드">
              </div>
              <div class="field-note" data-ref="gCharMeta" style="margin-top:6px;line-height:1.5"></div>
              <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:8px">
                <button type="button" class="btn btn-primary" data-ref="gBtnTurnaround">디자인 잠금 3면 기준도 생성 (AI)</button>
                <button type="button" class="btn btn-ghost" data-ref="gBtnRecipe">부위 조립 레시피 생성·실행 (코드, 엔진 불필요)</button>
              </div>
              <div class="field-note">실측: 36~64px 캐릭터 동작 줄을 AI로 통째로 그리면 뭉개지거나 자글거립니다. AI는 <b>정면·옆·뒤 기준 디자인 잠금</b>에만 쓰고, 실제 동작 시트는 <b>부위 조립 레시피</b>로 만드는 것이 가장 깔끔합니다.</div>
            </div>

            <hr style="border:none;border-top:1px solid var(--border);margin:14px 0">

            <div class="field">
              <div class="field-label"><span class="label">2단계: 투명 PNG → 실제 픽셀 시트 후처리 · 내보내기 (<code>px sprite</code>)</span></div>
              <div class="grid-2">
                <div>
                  <label class="field-note" for="g-sprite-img">입력 투명 PNG (<code>output/</code> 기준 경로)</label>
                  <input type="text" id="g-sprite-img" data-ref="gSpriteImg" placeholder="예: prompt/pastor_turnaround_00001_.png">
                </div>
                <div>
                  <label class="field-note" for="g-out-name">출력 시트 파일 이름</label>
                  <input type="text" id="g-out-name" data-ref="gOutName" placeholder="예: pastor_idle_down.png">
                </div>
              </div>
              <div class="grid-2" style="margin-top:6px">
                <div>
                  <label class="field-note">그림 속 칸 수 / 방향 / 축소 방식</label>
                  <div style="display:flex;gap:6px">
                    <input type="number" data-ref="gCells" value="3" min="1" max="16" style="width:70px" title="칸 수">
                    <select class="select" data-ref="gView" title="방향">
                      <option value="down">down (정면)</option>
                      <option value="right">right (옆면)</option>
                      <option value="up">up (뒷면)</option>
                    </select>
                    <select class="select" data-ref="gMethod" title="축소 방식">
                      <option value="pixeloe">PixelOE (윤곽 보존)</option>
                      <option value="box">면적 평균 (정확한 1/8용)</option>
                      <option value="auto">자동</option>
                    </select>
                  </div>
                </div>
                <div>
                  <label class="field-note">키(px) · 칸(WxH) · 피벗(x,y) · 테두리(hex)</label>
                  <div style="display:flex;gap:6px">
                    <input type="number" data-ref="gHeight" value="49" style="width:64px" title="캐릭터 키(px)">
                    <input type="text" data-ref="gCell" value="64x64" style="width:76px" title="칸 크기">
                    <input type="text" data-ref="gPivot" value="32,56" style="width:72px" title="발 피벗">
                    <input type="text" data-ref="gOutline" value="08080a" style="width:76px" title="테두리 색">
                  </div>
                </div>
              </div>
              <div style="display:flex;align-items:center;gap:12px;margin-top:8px">
                <label style="font-size:12px;display:flex;align-items:center;gap:4px"><input type="checkbox" data-ref="gDropBase"> 첫 칸(기준 프레임) 제외</label>
                <label style="font-size:12px;display:flex;align-items:center;gap:4px"><input type="checkbox" data-ref="gOnce"> 반복 안 함(loop=false)</label>
                <button type="button" class="btn btn-primary btn-sm" data-ref="gBtnSprite">후처리 · Unity 시트 내보내기</button>
              </div>
              <div class="field-note" data-ref="gSpriteResult"></div>
            </div>

            <hr style="border:none;border-top:1px solid var(--border);margin:14px 0">

            <div class="field">
              <div class="field-label"><span class="label">3단계: 시트·Unity 계약 검수 (<code>px validate</code>)</span></div>
              <div style="display:flex;gap:8px">
                <input type="text" data-ref="gValPath" placeholder="예: game/apostate">
                <button type="button" class="btn btn-ghost" data-ref="gBtnValidate">규칙 검수 실행</button>
              </div>
              <div class="field-note" data-ref="gValResult" style="margin-top:6px;white-space:pre-wrap"></div>
            </div>

            <hr style="border:none;border-top:1px solid var(--border);margin:14px 0">

            <div class="field">
              <div class="field-label"><span class="label">4단계: 이펙트 코드 렌더 (<code>pixelfx</code> + T7 Node) · 목업 · 출처 문서</span></div>
              <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
                <select class="select" data-ref="gFxSelect" style="max-width:220px"></select>
                <button type="button" class="btn btn-primary btn-sm" data-ref="gBtnFx">이펙트 렌더 (pixelfx)</button>
                <button type="button" class="btn btn-ghost btn-sm" data-ref="gBtnMockup">타깃 해상도 목업 합성</button>
                <button type="button" class="btn btn-ghost btn-sm" data-ref="gBtnProv">PROVENANCE · CREDITS 생성</button>
              </div>
              <div class="field-note">pixelfx는 MIT 라이선스(크레딧 필수, "Patch Pixel" 글꼴 제외)로 동작하며, 마스터 팔레트와 1비트 알파로 자동 변환됩니다.</div>
            </div>
          </div>

          <div class="gen-side">
            <div data-ref="gameMonitorSlot"></div>
            <section class="panel">
              <div class="panel-head">
                <h3 class="panel-title">게임 리소스 미리보기 · 대조 시트 (1x / 3x)</h3>
                <div class="panel-tools"><button type="button" class="btn btn-sm btn-ghost" data-ref="gRefresh">새로고침</button></div>
              </div>
              <div data-ref="gOutputs"></div>
            </section>
          </div>
        </div>
      </div>

      <div data-ref="singleWrap" hidden>
        <div class="gen-layout">
          <form class="panel gen-form" data-ref="form" novalidate autocomplete="off">
            <div class="panel-head">
              <h2 class="panel-title">단일 도트 만들기</h2>
              <div class="panel-tools">${helpLink('pixel', '? 도트 만들기')}</div>
            </div>
            <p class="panel-sub">픽셀 아트 리소스를 만듭니다. 그림을 그린 뒤 실제 도트 크기로 줄이고 팔레트 색 수를 제한해, 게임에 바로 쓸 수 있는 <b>실제 픽셀 크기</b> PNG로 저장합니다.</p>
            <div class="field">
              <div class="field-label"><span class="label">대상 종류</span>${tipIcon('pixel_subject')}</div>
              <div data-ref="subjectSlot"></div>
            </div>
            <div class="field">
              <div class="field-label"><label for="px-prompt">만들 대상</label>${tipIcon('pixel_prompt')}<span class="field-aside"><kbd>⌘</kbd>/<kbd>Ctrl</kbd>+<kbd>Enter</kbd> 생성</span></div>
              <textarea id="px-prompt" data-ref="prompt" rows="3" spellcheck="false" placeholder="예: red potion, glass bottle, cork"></textarea>
            </div>
            <div class="field">
              <div class="field-label"><span class="label" data-ref="widthLabel">도트 크기</span>${tipIcon('pixel_width')}</div>
              <div data-ref="widthSlot"></div>
              <div class="field-note" data-ref="pxNote"></div>
            </div>
            <div class="grid-2">
              <div class="field">
                <div class="field-label"><span class="label">색 수</span>${tipIcon('pixel_colors')}</div>
                <div data-ref="colorsSlot"></div>
              </div>
              <div class="field">
                <div class="field-label"><label for="px-dither">디더링</label>${tipIcon('pixel_dither')}</div>
                <select id="px-dither" class="select" data-ref="dither">
                  ${DITHERS.map(([v, t]) => `<option value="${v}">${t}</option>`).join('')}
                </select>
              </div>
            </div>
            <div class="field">
              <div data-ref="transSlot"></div>
              <div class="field-note" data-ref="transNote"></div>
            </div>
            <div class="grid-2">
              <div class="field">
                <div class="field-label"><label for="px-name">파일 이름</label>${tipIcon('pixel_name')}</div>
                <input type="text" id="px-name" data-ref="name" placeholder="예: potion_red" maxlength="40" spellcheck="false" autocapitalize="off">
                <div class="field-note" data-ref="nameNote"></div>
              </div>
              <div class="field">
                <div class="field-label"><label for="px-preset">모델 프리셋</label>${tipIcon('preset')}${helpLink('models')}</div>
                <div data-ref="presetSlot"></div>
              </div>
            </div>
            <details class="fold" data-ref="moreFold">
              <summary>생성 크기 · 추가 네거티브</summary>
              <div class="fold-body">
                <div class="field">
                  <div class="field-label"><span class="label">생성 크기</span>${tipIcon('pixel_gen_size')}</div>
                  <div data-ref="sizeSlot"></div>
                </div>
                <div class="field">
                  <div class="field-label"><label for="px-negative">추가 네거티브</label>${tipIcon('negative')}</div>
                  <textarea id="px-negative" data-ref="negative" rows="2" spellcheck="false" placeholder="예: shadow, outline"></textarea>
                </div>
              </div>
            </details>
            <div class="grid-2">
              <div class="field">
                <div class="field-label"><label for="px-count">장수</label>${tipIcon('count')}</div>
                <div data-ref="countSlot"></div>
              </div>
              <div class="field">
                <div class="field-label"><label for="px-seed">시드</label>${tipIcon('seed')}</div>
                <div data-ref="seedSlot"></div>
              </div>
            </div>
            <div class="submit-bar">
              <div class="submit-info">
                <div class="eta" data-ref="eta"></div>
                <div class="guard-reason" data-ref="reason" hidden></div>
              </div>
              <button type="submit" class="btn btn-primary btn-lg" data-ref="submit">도트 생성</button>
            </div>
          </form>
          <div class="gen-side">
            <div data-ref="monitorSlot"></div>
            <section class="panel">
              <div class="panel-head">
                <h3 class="panel-title">도트 결과</h3>
                <div class="panel-tools"><button type="button" class="btn btn-sm btn-ghost" data-ref="refresh">새로고침</button></div>
              </div>
              <div data-ref="resultsSlot"></div>
            </section>
          </div>
        </div>
      </div>`;
    $ = refs(el);
    const opts = lsGet(OPTS_KEY, {}) || {};
    sizeTouched = !!opts.sizeTouched;

    modePicker = segPicker({
      label: '도트 모드',
      items: [
        ['game', '풀 도트 게임 리소스 (프로필·시트·검수·이펙트)'],
        ['single', '단일 도트 생성 (간편)'],
      ],
      value: opts.tabMode || 'game',
      onChange: changed,
    });
    $.modeSlot.append(modePicker.el);

    // 게임 리소스 이벤트 연결
    $.gProfile.addEventListener('change', () => loadGameOverview($.gProfile.value));
    $.gChar.addEventListener('change', renderCharDetail);
    $.gView.addEventListener('change', () => { $.gOutName.value = `${$.gChar.value}_${$.gView.value}.png`; });
    $.gRefresh.addEventListener('click', () => loadGameOverview($.gProfile.value || 'apostate'));

    $.gBtnTurnaround.addEventListener('click', () => withBusy($.gBtnTurnaround, async () => {
      const reason = engineBlockReason();
      if (reason) { toast(reason, 'warn'); return; }
      const res = await api('/api/game/turnaround', {
        method: 'POST',
        body: { profile: $.gProfile.value, char: $.gChar.value, seed: Number($.gSeed.value) || 2001 },
      });
      toast(`디자인 잠금 3면 기준도 작업을 대기열에 넣었습니다 (포즈: ${res.pose})`);
    }));

    $.gBtnRecipe.addEventListener('click', () => withBusy($.gBtnRecipe, async () => {
      const res = await api('/api/game/action', {
        method: 'POST',
        body: { profile: $.gProfile.value, action: 'recipe_run', char: $.gChar.value },
      });
      toast(`레시피 생성·실행 및 검수 완료 (${res.sheets.length}개 시트)`);
      await loadGameOverview($.gProfile.value);
    }));

    $.gBtnSprite.addEventListener('click', () => withBusy($.gBtnSprite, async () => {
      const [cw, ch] = $.gCell.value.split(/[x,]/i).map((n) => parseInt(n, 10));
      const [px, py] = $.gPivot.value.split(/[x,]/i).map((n) => parseInt(n, 10));
      const res = await api('/api/game/sprite', {
        method: 'POST',
        body: {
          profile: $.gProfile.value,
          char: $.gChar.value,
          view: $.gView.value,
          image: $.gSpriteImg.value.trim(),
          name: $.gOutName.value.trim(),
          cells: Number($.gCells.value) || 3,
          method: $.gMethod.value,
          height: Number($.gHeight.value) || 48,
          cell: [cw || 64, ch || 64],
          pivot: [px || 32, py || 56],
          outline: $.gOutline.value.trim(),
          drop_base: $.gDropBase.checked,
          once: $.gOnce.checked,
        },
      });
      const v = res.validation;
      $.gSpriteResult.textContent = `${v.ok ? '✅ 검수 PASS' : '❌ 검수 FAIL'} · 배율 1/${res.scale_denom} · 칸별 키(px): [${res.heights.join(', ')}]${v.errors.length ? ' — ' + v.errors.join('; ') : ''}`;
      toast(v.ok ? '스프라이트 시트 내보내기 및 검수 완료' : '시트 내보내기 완료 (검수 경고 확인)', v.ok ? 'info' : 'warn');
      await loadGameOverview($.gProfile.value);
    }));

    $.gBtnValidate.addEventListener('click', () => withBusy($.gBtnValidate, async () => {
      const res = await api('/api/game/validate', {
        method: 'POST',
        body: { profile: $.gProfile.value, path: $.gValPath.value.trim() },
      });
      if (!res.results.length) {
        $.gValResult.textContent = res.message || '검사할 파일이 없습니다.';
        return;
      }
      const lines = res.results.map((r) => `${r.ok ? 'PASS' : 'FAIL'}  ${r.rel || r.path} (${r.frames}f, 칸 ${JSON.stringify(r.cell)}, 피벗 ${JSON.stringify(r.pivot)})${r.errors.length ? ' — ' + r.errors.join('; ') : ''}`);
      for (const ce of res.cross_errors || []) lines.push(`FAIL  [동작 간 일관성] ${ce}`);
      $.gValResult.textContent = lines.join('\n');
      toast(res.ok ? `검수 통과 (${res.results.length}개 시트)` : '검수 실패 항목이 있습니다', res.ok ? 'info' : 'warn');
    }));

    $.gBtnFx.addEventListener('click', () => withBusy($.gBtnFx, async () => {
      const res = await api('/api/game/fx', {
        method: 'POST',
        body: { profile: $.gProfile.value, effect: $.gFxSelect.value },
      });
      toast(`pixelfx 이펙트 ${res.effects.length}종 렌더 및 팔레트 변환 완료`);
      await loadGameOverview($.gProfile.value);
    }));

    $.gBtnMockup.addEventListener('click', () => withBusy($.gBtnMockup, async () => {
      await api('/api/game/action', {
        method: 'POST',
        body: { profile: $.gProfile.value, action: 'mockup' },
      });
      toast('타깃 해상도 목업(1x / 3x) 합성 완료');
      await loadGameOverview($.gProfile.value);
    }));

    $.gBtnProv.addEventListener('click', () => withBusy($.gBtnProv, async () => {
      const res = await api('/api/game/action', {
        method: 'POST',
        body: { profile: $.gProfile.value, action: 'provenance' },
      });
      toast(`PROVENANCE.md (${res.count}개 에셋) 및 CREDITS.md 생성 완료`);
      await loadGameOverview($.gProfile.value);
    }));

    subject = segPicker({
      label: '대상 종류',
      items: SUBJECTS.map(([v, t, , tip]) => [v, t, tip]),
      value: opts.subject || 'object',
      onChange: (v) => {
        if (!sizeTouched) size.set(SUBJECTS.find((s) => s[0] === v)[2]);
        if (v !== 'scene') transparent.set(true);
        changed();
      },
    });
    $.subjectSlot.append(subject.el);
    width = segPicker({ label: '도트 크기', items: WIDTHS.map((w) => [w, `${w}`]), value: Number(opts.width) || 128, onChange: changed });
    $.widthSlot.append(width.el);
    colors = segPicker({ label: '색 수', items: COLORS.map((c) => [c, `${c}색`]), value: Number(opts.colors) || 32, onChange: changed });
    $.colorsSlot.append(colors.el);
    $.dither.value = DITHERS.some(([v]) => v === opts.dither) ? opts.dither : 'none';
    $.dither.addEventListener('change', changed);
    transparent = switchToggle({ id: 'px-trans', label: '투명 배경', value: opts.transparent !== false, onChange: changed });
    $.transSlot.append(transparent.el);

    preset = presetSelect({ id: 'px-preset', allowDefault: true, onChange: changed });
    preset.set(typeof opts.preset === 'string' ? opts.preset : '');
    $.presetSlot.append(preset.el);
    $.presetSlot.closest('.field').before(stylePicker());
    const defSize = SUBJECTS.find((s) => s[0] === subject.get())[2];
    size = sizePicker({
      value: (sizeTouched && opts.size) || defSize, idPrefix: 'px-size',
      onChange: () => { sizeTouched = true; changed(); },
    });
    $.sizeSlot.append(size.el);
    count = countStepper({ id: 'px-count', value: opts.count || 1, min: 1, max: 16, onChange: changed });
    $.countSlot.append(count.el);
    seed = seedInput({ id: 'px-seed', onChange: refresh });
    $.seedSlot.append(seed.el);

    $.prompt.value = typeof opts.prompt === 'string' ? opts.prompt : '';
    $.name.value = typeof opts.name === 'string' ? opts.name : '';
    $.negative.value = typeof opts.negative === 'string' ? opts.negative : '';
    validName();

    for (const ta of [$.prompt, $.negative]) {
      ta.addEventListener('input', () => { persistLater(); refresh(); });
      ta.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
          e.preventDefault();
          submit();
        }
      });
    }
    $.name.addEventListener('input', () => { validName(); persistLater(); });
    $.form.addEventListener('submit', (e) => {
      e.preventDefault();
      submit();
    });
    $.form.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' || e.metaKey || e.ctrlKey || e.isComposing) return;
      const t = e.target;
      if (!(t instanceof HTMLInputElement)) return;
      e.preventDefault();
      if (t.type !== 'checkbox' && t.type !== 'radio') t.dispatchEvent(new Event('change', { bubbles: true }));
    });

    guard = guardButton($.submit, $.reason);
    guard.update(engineBlockReason());

    monitor = jobMonitor({
      variant: 'compact',
      title: '도트 작업',
      filter: (j) => !!j.spec && (j.spec.mode === 'pixel' || j.spec.cutout),
      emptyTitle: '진행 중인 도트 작업이 없습니다',
    });
    $.monitorSlot.append(monitor.el);

    results = galleryGrid({
      params: { folder: projectFolder('pixel'), kind: 'pixel' },
      pageSize: 36,
      infinite: true,
      emptyTitle: '아직 만든 도트가 없습니다',
      emptyText: '왼쪽에서 대상과 도트 크기를 고르고 [도트 생성]을 누르세요.',
    });
    $.resultsSlot.append(results.el);
    on('project', () => results.setParams({ folder: projectFolder('pixel'), kind: 'pixel' }));
    results.reload();
    $.refresh.addEventListener('click', () => results.reload());
    refresh();
    loadGameOverview('apostate');

    const reload = debounce(() => {
      if (visible) {
        results.reload();
        loadGameOverview($.gProfile.value || 'apostate');
      } else {
        stale = true;
      }
    }, 700);
    on('status', () => { guard.update(engineBlockReason()); monitor.update(); });
    on('sse', () => { guard.update(engineBlockReason()); monitor.update(); });
    on('presets', () => preset.refresh());
    on('jobs', () => monitor.update());
    on('job-removed', () => monitor.update());
    on('preview', () => monitor.update());
    on('job', (job, prev) => {
      monitor.update();
      if (job.spec && (job.spec.mode === 'pixel' || job.spec.cutout) && job.status === 'done' && (!prev || prev.status !== 'done')) reload();
    });
    on('tick', () => { if (visible) monitor.tick(); });
    on('gallery-changed', reload);
  }

  return {
    id: 'pixel',
    title: '도트',
    mount,
    show() {
      visible = true;
      if (stale) {
        stale = false;
        results.reload();
        loadGameOverview(($ && $.gProfile.value) || 'apostate');
      }
      monitor.update();
    },
    hide() {
      visible = false;
    },
    isDirty: () => false,
  };
}
