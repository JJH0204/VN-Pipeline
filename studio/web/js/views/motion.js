// 모션 탭 (STUDIO_SPEC §11): 영상 속 한 사람의 동작 → Unity Humanoid 애니메이션(FBX)
// 추정은 서버가 scripts/motion.sh 하위 프로세스로 돌린다(30초 영상 ≈ 35~40분, 탭을 닫아도 계속).
// 진행은 SSE 'motion' 이벤트(app.js가 store.motion에 넣고 emit), 클립·시간 상수는 GET /api/motion.
import { h, refs, lsGet, lsSet, fmtDuration, fmtClock, fmtBytes, roundEta, encodePath } from '../util.js';
import { tipIcon, helpLink, toast, withBusy, confirmDialog, openModal, badge, emptyState, safe, guardButton, spinner } from '../ui.js';
import { api } from '../api.js';
import { on, store, saleMode } from '../store.js';
import { segPicker, switchToggle } from './pixel.js';

const OPTS_KEY = 'vn.motion.opts';
const NAME_RE = /^[\p{L}\p{N}_][\p{L}\p{N}_.-]{0,59}$/u; // 서버(studio/motion.py NAME_RE)와 같은 규칙: 폴더 이름
const SMOOTH = {
  light: ['약하게 (기본)', '빠른 손동작을 덜 지웁니다. 춤·손동작에 알맞습니다.'],
  strong: ['강하게', '떨림을 가장 많이 지웁니다. 빠른 손 흔들기는 작아질 수 있습니다.'],
  off: ['끄기', '추정값 그대로입니다(떨림 포함). 비교용입니다.'],
};
const SOURCES = [['own', '직접 촬영 (출연자 동의)'], ['ai_video', '직접 만든 AI 영상'], ['third_party', '남의 영상'],
  ['library', '영상 라이브러리 (약관 확인 필요)'], ['service', '서비스 결과물 (약관 확인 필요)'], ['unknown', '출처 모름']];
const CHOREOS = [['own', '자체 안무'], ['none', '안무 아님 (걷기·공격 등)'], ['third_party', '남의 안무 (챌린지·K-pop 등)']];
const LEVEL = { ok: ['🟢 문제 없음', 'ok'], check: ['🟡 확인 필요', 'warn'], no: ['🔴 제한', 'bad'] };
const HANDS = {
  A: ['손 A', 'ok', '손 클로즈업까지 써도 됩니다'],
  B: ['손 B', 'warn', '전신·허리 위 샷까지 쓰고, 손 클로즈업은 피하세요'],
  C: ['손 C', 'bad', '전신 원거리 샷·뒷줄 댄서·1차 시안에만 쓰세요'],
};
const STAGES = ['대기', '자르기', '모델 불러오기', '추정', 'FBX 변환'];
const TEXT_STAGES = ['대기', '모델 불러오기', '가져오기', 'FBX 변환']; // 글로 만들기 (motion/cli.py text)
const STATUS = { waiting: ['대기 중', 'info'], running: ['만드는 중', 'accent'], done: ['완료', 'ok'], error: ['실패', 'bad'], cancelled: ['취소됨', 'muted'] };

const tc = (sec) => `${Math.floor(sec / 60)}:${(sec % 60).toFixed(1).padStart(4, '0')}`; // 1:05.3
const frameUrl = (name, i) => `/files/motion/${encodePath(name)}/frames/f${String(i).padStart(6, '0')}.jpg`;
// 수평 이동: 루트 모션 그대로 / 제자리 / 둘 다 (motion.cli --in-place, --both)
const TRAVEL = [['root', '루트 그대로', '영상 속 이동을 그대로 (고정 카메라, 공격 스텝 등)'],
  ['inplace', '제자리', '수평 이동을 없앱니다 (카메라가 움직인 영상, 걷기·대기 같은 게임용 제자리 클립)'],
  ['both', '둘 다', '루트판과 제자리판(_inplace)을 함께 내보냅니다']];
const travelBody = (t) => ({ in_place: t === 'inplace', both: t === 'both' });
const vLabel = (v) => SMOOTH[v.smooth][0].replace(' (기본)', '') + (v.in_place ? ' · 제자리' : '') + (v.foot_lock ? ' · 발 고정' : '') + (v.heels ? ' · 힐 보정' : '');
const options = (list) => list.map(([v, t]) => `<option value="${v}">${t}</option>`).join('');

/** 큰 영상은 진행률이 보여야 해서 fetch 대신 XHR */
function uploadVideo(file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/motion/uploads');
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    xhr.onload = () => {
      let d = null;
      try { d = JSON.parse(xhr.responseText); } catch { /* 무시 */ }
      if (xhr.status === 200 && d) resolve(d);
      else reject(new Error((d && d.error) || `영상을 올리지 못했습니다 (HTTP ${xhr.status})`));
    };
    xhr.onerror = () => reject(new Error('영상을 올리는 중 연결이 끊겼습니다'));
    const fd = new FormData();
    fd.append('video', file);
    xhr.send(fd);
  });
}

export function createMotionView() {
  let $ = null;
  let up = null; // 올린 영상 {id, filename, size, fps, frames, duration, width, height}
  let videoUrl = null;
  let pick = null; // [x, y] 원본 픽셀
  let smooth;
  let travel;
  let footLock;
  let heels;
  let guard;
  let timing = { load: 15, per_frame: 2.3, per_detect: 9, export: 15 };
  let clips = [];
  let dismissed = '';
  let runRefs = null;

  // ---------------------------------------------------------------- 새 클립 폼
  function segment() {
    const start = Math.max(0, Number($.start.value) || 0);
    const total = up ? up.duration : 0;
    const dur = Math.max(0, Number($.dur.value) || 0);
    const len = total ? Math.max(0, Math.min(dur || total - start, total - start)) : dur;
    return { start, dur, len, frames: up ? Math.round(len * up.fps) : 0 };
  }
  function estimate(frames) {
    const det = Math.max(0, Number($.det.value) || 0);
    const per = det ? ((det - 1) * timing.per_frame + timing.per_detect) / det : timing.per_frame;
    return timing.load + timing.export + frames * per;
  }
  function refresh() {
    if (!$) return;
    const s = segment();
    $.segNote.textContent = up
      ? `구간 ${tc(s.start)} ~ ${tc(s.start + s.len)} (${s.len.toFixed(1)}초, 약 ${s.frames}프레임)`
      : '';
    $.eta.textContent = up && s.frames
      ? `예상 약 ${fmtDuration(roundEta(estimate(s.frames)))} (${s.frames}프레임). 탭을 닫아도 계속됩니다.`
      : '';
    $.smoothNote.textContent = SMOOTH[smooth.get()][1];
    validName();
    const active = store.motion && ['waiting', 'running'].includes(store.motion.status);
    guard.update(active ? '모션 작업이 진행 중입니다. 한 번에 하나만 만들 수 있습니다.' : '');
  }
  function persist() {
    lsSet(OPTS_KEY, { smooth: smooth.get(), travel: travel.get(), foot_lock: footLock.get(), heels: heels.get(), focal: $.focal.value, det: $.det.value, source: $.source.value, choreo: $.choreo.value });
  }
  function validName() {
    const v = $.name.value.trim();
    const bad = v && !NAME_RE.test(v);
    const dup = v && clips.some((c) => c.name === v);
    $.name.classList.toggle('invalid', !!(bad || dup));
    $.nameNote.textContent = bad ? '글자·숫자·_ . - 만 쓸 수 있습니다 (폴더 이름이 됩니다).'
      : dup ? '같은 이름의 클립이 있습니다. 다른 이름을 쓰세요.'
        : `저장 위치: output/motion/${v || '이름'}/`;
    return v && !bad && !dup;
  }

  async function chooseFile(file) {
    if (!file) return;
    if (!/^video\//.test(file.type) && !/\.(mp4|mov|m4v|mkv|webm|avi)$/i.test(file.name)) {
      toast('영상 파일(mp4·mov·m4v·mkv·webm·avi)을 고르세요.', 'warn');
      return;
    }
    up = null;
    pick = null;
    $.videoPart.hidden = true;
    $.upload.hidden = false;
    $.upBar.style.width = '0%';
    $.upText.textContent = `${file.name} 올리는 중… (${fmtBytes(file.size)})`;
    try {
      up = await uploadVideo(file, (p) => {
        $.upBar.style.width = `${(p * 100).toFixed(1)}%`;
        $.upText.textContent = p < 1 ? `${file.name} 올리는 중… ${Math.round(p * 100)}% (${fmtBytes(file.size)})` : '영상 정보를 읽는 중…';
      });
    } catch (e) {
      $.upText.textContent = e.message;
      toast(e.message, 'error');
      return;
    }
    $.upload.hidden = true;
    if (videoUrl) URL.revokeObjectURL(videoUrl);
    videoUrl = URL.createObjectURL(file);
    $.video.src = videoUrl;
    $.videoNote.hidden = true;
    $.videoInfo.textContent = `${up.filename} · ${up.width}×${up.height} · ${up.fps}fps · ${up.duration.toFixed(1)}초 · ${fmtBytes(up.size)}`;
    $.start.value = '0';
    $.dur.value = '0';
    $.start.max = String(up.duration);
    if (!$.name.value.trim()) {
      $.name.value = file.name.replace(/\.[^.]+$/, '').replace(/[^\p{L}\p{N}_.-]+/gu, '_').replace(/^[.-]+/, '').slice(0, 50);
    }
    $.videoPart.hidden = false;
    loadPickFrame();
    refresh();
  }

  function loadPickFrame() {
    if (!up) return;
    pick = null;
    $.marker.hidden = true;
    const t = segment().start;
    $.pickNote.textContent = `시작 프레임(${tc(t)})을 불러오는 중…`;
    $.pickImg.onload = () => {
      $.pickNote.textContent = '여러 명이 나오면 따라갈 사람을 누르세요. 누르지 않으면 맨 왼쪽 사람을 따라갑니다.';
    };
    $.pickImg.onerror = () => { $.pickNote.textContent = '시작 프레임을 읽지 못했습니다. 시작 위치를 바꿔 보세요.'; };
    $.pickImg.src = `/api/motion/uploads/${encodeURIComponent(up.id)}/frame?t=${t}`;
  }
  let pickTimer = 0;
  function startChanged() {
    clearTimeout(pickTimer);
    pickTimer = setTimeout(loadPickFrame, 600); // 고른 사람은 시작 프레임 기준이라 시작이 바뀌면 다시 고른다
    refresh();
  }
  function onPickClick(e) {
    if (!up || !$.pickImg.naturalWidth) return;
    const r = $.pickImg.getBoundingClientRect();
    const fx = (e.clientX - r.left) / r.width;
    const fy = (e.clientY - r.top) / r.height;
    if (fx < 0 || fx > 1 || fy < 0 || fy > 1) return;
    pick = [Math.round(fx * up.width), Math.round(fy * up.height)];
    $.marker.style.left = `${fx * 100}%`;
    $.marker.style.top = `${fy * 100}%`;
    $.marker.hidden = false;
    $.pickNote.textContent = `고른 점: ${pick[0]}, ${pick[1]} (원본 픽셀). 이 사람이 시작 프레임에서 가장 가까운 사람으로 잡힙니다.`;
  }

  async function submit() {
    if (!up) return toast('먼저 영상을 올리세요.', 'warn');
    const s = segment();
    if (up.duration && s.start >= up.duration) return toast('시작 위치가 영상 길이보다 깁니다.', 'warn');
    for (const [el, msg] of [[$.source, '원본 영상의 출처를 고르세요.'], [$.snote, '원본 설명(어디서 났는지·링크)을 적으세요.'],
      [$.choreo, '안무의 출처를 고르세요.'], [$.cnote, '안무 설명(안무 이름·원작자, 안무가 아니면 동작 이름)을 적으세요.']]) {
      if (!el.value.trim()) {
        el.focus();
        return toast(msg, 'warn');
      }
    }
    if (!validName()) {
      $.name.focus();
      return toast('클립 이름을 확인하세요.', 'warn');
    }
    persist();
    const body = {
      upload: up.id, name: $.name.value.trim(), start: s.start, duration: s.dur, pick,
      det_every: Math.max(0, Math.round(Number($.det.value) || 0)), smooth: smooth.get(), ...travelBody(travel.get()), foot_lock: footLock.get(), heels: heels.get(),
      focal_px: Number($.focal.value) || null,
      source: $.source.value, source_note: $.snote.value.trim(), choreo: $.choreo.value, choreo_note: $.cnote.value.trim(),
      reasons: $.reasons.value.split('\n').map((x) => x.trim()).filter(Boolean),
    };
    const res = await withBusy($.submit, () => api('/api/motion/runs', { method: 'POST', body }).catch(() => null));
    if (!res) return;
    dismissed = '';
    store.motion = res.run;
    renderRun();
    $.runSlot.scrollIntoView({ behavior: 'smooth', block: 'start' });
    toast(`모션 작업을 시작했습니다: ${res.run.name}`, 'success');
  }

  function freeName(el) {
    const v = el.value.trim();
    const ok = NAME_RE.test(v) && !clips.some((c) => c.name === v);
    if (!ok) {
      el.focus();
      toast(v ? '클립 이름은 글자·숫자·_ . - 만, 이미 있는 이름은 안 됩니다.' : '클립 이름을 적으세요.', 'warn');
    }
    return ok && v;
  }
  async function submitText() {
    const prompt = $.tprompt.value.trim();
    if (!prompt) return toast('만들 동작을 영어 문장으로 적으세요.', 'warn');
    const name = freeName($.tname);
    if (!name) return;
    const body = { prompt, name, seconds: Number($.tsec.value) || 0, seed: Math.max(0, Math.round(Number($.tseed.value) || 0)) };
    const res = await withBusy($.tsubmit, () => api('/api/motion/text', { method: 'POST', body }).catch(() => null));
    if (!res) return;
    dismissed = '';
    store.motion = res.run;
    renderRun();
    toast(`글로 만들기를 시작했습니다: ${name}`, 'success');
  }
  async function submitImport() {
    const file = $.ifile.files[0];
    if (!file) return toast('FBX·BVH 파일을 고르세요.', 'warn');
    for (const [el, msg] of [[$.isource, '파일 출처를 고르세요.'], [$.isnote, '출처 설명(사이트·약관·링크)을 적으세요.'],
      [$.ichoreo, '안무의 출처를 고르세요.'], [$.icnote, '안무·동작 이름을 적으세요.']]) {
      if (!el.value.trim()) {
        el.focus();
        return toast(msg, 'warn');
      }
    }
    const name = freeName($.iname);
    if (!name) return;
    const fd = new FormData();
    for (const [k, el] of [['name', $.iname], ['source', $.isource], ['source_note', $.isnote], ['choreo', $.ichoreo], ['choreo_note', $.icnote]]) {
      fd.append(k, el.value.trim());
    }
    fd.append('file', file);
    const res = await withBusy($.isubmit, () => api('/api/motion/import', { method: 'POST', body: fd, timeout: 330000 }).catch(() => null));
    if (!res) return;
    toast(`가져왔습니다: ${res.message || name}`, 'success');
    $.ifile.value = '';
    $.iname.value = '';
    loadClips();
  }

  // ---------------------------------------------------------------- 진행 카드
  function renderRun() {
    const st = store.motion;
    runRefs = null;
    $.runSlot.replaceChildren();
    if (!st || dismissed === st.id) return;
    const active = st.status === 'waiting' || st.status === 'running';
    const [label, kind] = STATUS[st.status] || [st.status, 'muted'];
    const list = st.kind === 'text' ? TEXT_STAGES : STAGES;
    const cur = list.indexOf(st.stage);
    const stages = h('ol', { class: 'mo-stages' }, list.map((s, i) => h('li', {
      class: st.status === 'done' || i < cur ? 'is-done' : i === cur ? 'is-cur' : '',
    }, s === '추정' && st.frames ? `추정 ${st.frame}/${st.frames}` : s)));
    const pct = st.status === 'done' || st.stage === 'FBX 변환' ? 100 : st.kind === 'text' ? (100 * Math.max(0, cur)) / list.length
      : st.frames ? (100 * st.frame) / st.frames : 0;
    const time = h('div', { class: 'mo-run-time' });
    const actions = h('div', { class: 'mo-actions' });
    if (active) {
      actions.append(h('button', { type: 'button', class: 'btn btn-sm btn-danger-ghost', onclick: safe(cancelRun) }, '취소'));
    } else {
      if (st.status === 'done') {
        actions.append(h('button', {
          type: 'button', class: 'btn btn-sm btn-primary',
          onclick: () => { const c = clips.find((x) => x.name === st.name); if (c) openPreview(c); },
        }, '미리보기'));
      }
      actions.append(h('button', { type: 'button', class: 'btn btn-sm btn-ghost', onclick: () => { dismissed = st.id; renderRun(); } }, '닫기'));
    }
    const card = h('section', { class: `panel mo-run is-${st.status}` },
      h('div', { class: 'panel-head' },
        h('h3', { class: 'panel-title' }, `모션: ${st.name}`), badge(label, kind)),
      stages,
      h('div', { class: `progress${st.status === 'waiting' ? ' indeterminate' : ''}` },
        h('div', { class: 'progress-bar', style: { width: `${pct.toFixed(1)}%` } })),
      time,
      st.wait_reason ? h('div', { class: 'field-note' }, st.wait_reason) : null,
      active && st.frame > 0 && st.stage === '추정'
        ? h('img', { class: 'mo-live', src: frameUrl(st.name, st.frame - 1), alt: `추정한 마지막 프레임 (${st.frame})` }) : null,
      active ? h('div', { class: 'field-note' }, '브라우저 탭을 닫아도 계속됩니다. 만드는 동안 이미지 생성은 미루세요 (메모리를 같이 씁니다).') : null,
      st.error ? h('div', { class: 'mo-error' }, st.error) : null,
      st.log_tail && st.status !== 'done'
        ? h('details', { class: 'fold', open: st.status === 'error' }, h('summary', {}, '로그 끝부분'),
          h('pre', { class: 'log-view mo-log' }, st.log_tail.join('\n'))) : null,
      actions);
    $.runSlot.append(card);
    runRefs = { time, st };
    tick();
  }
  function tick() {
    if (!runRefs) return;
    const { time, st } = runRefs;
    const now = Date.now() / 1000;
    const parts = [];
    if (st.started) parts.push(`경과 ${fmtClock((st.finished || now) - st.started)}`);
    if (st.status === 'running' && st.eta != null) parts.push(`남은 시간 약 ${fmtDuration(roundEta(Math.max(0, st.eta - (now - st.updated))))}`);
    if (st.status === 'waiting') parts.push(`예상 ${fmtDuration(roundEta(st.estimate))}`);
    time.textContent = parts.join(' · ');
  }
  async function cancelRun() {
    const st = store.motion;
    const ok = await confirmDialog({
      title: '모션 작업 취소', message: `${st.name} 만들기를 멈출까요?`,
      detail: '지금까지 추정한 프레임은 남지만 FBX는 만들어지지 않습니다. 같은 이름으로 다시 만들려면 이 클립을 먼저 지우세요.',
      confirmText: '작업 취소', cancelText: '계속 만들기', danger: true,
    });
    if (!ok) return;
    const res = await api('/api/motion/runs/cancel', { method: 'POST' });
    store.motion = res.run;
    renderRun();
    loadClips();
  }

  // ---------------------------------------------------------------- 클립 목록
  async function loadClips() {
    const d = await api('/api/motion', { silent: true }).catch(() => null);
    if (!d) {
      $.clips.replaceChildren(emptyState({ icon: '!', title: '클립 목록을 불러오지 못했습니다', text: '[새로고침]을 눌러 다시 시도하세요.' }));
      return;
    }
    timing = d.timing || timing;
    clips = d.clips || [];
    if (d.run && (!store.motion || store.motion.id === d.run.id)) store.motion = d.run;
    renderClips();
    renderRun();
    refresh();
  }
  function renderClips() {
    if (!clips.length) {
      $.clips.replaceChildren(emptyState({ icon: '🕺', title: '아직 만든 모션 클립이 없습니다', text: '왼쪽에서 영상을 올리고 [만들기]를 누르세요.' }));
      return;
    }
    $.clips.replaceChildren(...clips.map(clipCard));
  }
  function clipCard(c) {
    const lv = c.license && LEVEL[c.license.level];
    const hd = c.hands && HANDS[c.hands.grade];
    const v0 = c.variants[0];
    const busy = c.running;
    const handTip = hd && `${hd[2]} — 손 상자 64px 넘는 프레임 왼손 ${Math.round(c.hands.over64_left * 100)}% · 오른손 ${Math.round(c.hands.over64_right * 100)}%, 사람 키 ${c.hands.person_height_px}px`;
    const head = h('div', { class: 'mo-clip-head' },
      h('strong', { class: 'mo-clip-name' }, c.name),
      busy ? badge('만드는 중', 'accent') : c.incomplete ? badge('미완성', 'muted', '추정이 끝나지 않았습니다 (취소·실패·Studio 종료)') : null,
      lv ? badge(lv[0], lv[1], (c.license.reasons || []).join('\n')) : null,
      c.tool === 'momask' ? badge('시안용', 'warn', 'MoMask 글→모션: 학습 데이터(AMASS)가 비상업이라 판매용 결과물에 쓰지 마세요') : null,
      c.tool === 'import' ? badge('가져온 파일', 'muted') : null,
      hd ? badge(hd[0], hd[1], handTip) : null);
    const meta = v0 ? `${v0.frames}프레임 · ${(v0.frames / v0.fps).toFixed(1)}초 · ${v0.fps}fps${c.created ? ` · ${c.created}` : ''}` : '';
    const body = [head, meta ? h('div', { class: 'mo-clip-meta' }, meta) : null, c.prompt ? h('div', { class: 'mo-clip-meta' }, `“${c.prompt}”`) : null,
      c.camera ? h('div', { class: 'mo-clip-meta', title: '추정에 쓴 카메라 초점 거리 (--focal-px · 촬영 폴더 takes.csv · SAM 기본값=화면 대각선)' },
        `초점 거리 ${c.camera.focal_px}px (${c.camera.source === 'sam_default' ? 'SAM 기본값' : c.camera.source === '--focal-px' ? '직접 입력' : c.camera.source})`) : null];
    if (lv || hd) {
      body.push(h('details', { class: 'mo-why' }, h('summary', {}, '출처·손 등급 보기'),
        h('ul', {}, (c.license?.reasons || []).map((r) => h('li', {}, r)), hd ? h('li', {}, `손 등급 ${c.hands.grade}: ${handTip}`) : null)));
    }
    if (c.variants.length) {
      body.push(h('div', { class: 'chip-row mo-variants' }, h('span', { class: 'muted' }, '보정:'),
        c.variants.map((v) => h('span', { class: 'chip chip-sm' }, vLabel(v)))));
    }
    const actions = h('div', { class: 'mo-actions' });
    if (c.variants.some((v) => v.fbx_url)) {
      actions.append(h('button', { type: 'button', class: 'btn btn-sm btn-primary', onclick: () => openPreview(c) }, '미리보기'));
    }
    for (const v of c.variants) {
      actions.append(h('a', {
        class: 'btn btn-sm', download: '', href: `/api/motion/clips/${encodeURIComponent(c.name)}/bundle?variant=${v.key}`,
        title: 'FBX + .motion.json + 가이드 오디오 + 기준 T자세 + Unity 설정 README (zip)',
      }, c.variants.length > 1 ? `Unity용 묶음 (${vLabel(v)})` : 'Unity용 묶음'));
    }
    if (c.incomplete && c.log_url) {
      actions.append(h('a', { class: 'btn btn-sm btn-ghost', href: c.log_url, target: '_blank', rel: 'noopener' }, '로그'));
    }
    actions.append(h('button', { type: 'button', class: 'btn btn-sm btn-danger-ghost', disabled: busy, onclick: safe(() => deleteClip(c)) }, '삭제'));
    body.push(actions);
    if (c.variants.length && !busy && c.frames_url) body.push(exportRow(c)); // 가져온·글로 만든 클립은 추정 프레임이 없다
    return h('article', { class: 'mo-clip' }, body);
  }
  function exportRow(c) {
    const sel = h('select', { class: 'select select-sm', 'aria-label': '보정' },
      Object.entries(SMOOTH).map(([k, [t]]) => h('option', { value: k }, t)));
    sel.value = c.variants.some((v) => v.smooth === 'strong') ? 'off' : 'strong';
    const tr = h('select', { class: 'select select-sm', 'aria-label': '수평 이동' },
      TRAVEL.map(([k, t, tip]) => h('option', { value: k, title: tip }, t)));
    const fl = h('input', { type: 'checkbox' });
    const hl = h('input', { type: 'checkbox' });
    const btn = h('button', { type: 'button', class: 'btn btn-sm' }, '내보내기');
    btn.addEventListener('click', safe(async () => {
      const res = await withBusy(btn, () => api(`/api/motion/clips/${encodeURIComponent(c.name)}/export`, {
        method: 'POST', body: { smooth: sel.value, ...travelBody(tr.value), foot_lock: fl.checked, heels: hl.checked }, timeout: 330000,
      }));
      toast(`다시 내보냈습니다: ${res.message || c.name}`, 'success');
      loadClips();
    }));
    return h('details', { class: 'mo-export' }, h('summary', {}, '다른 보정으로 다시 내보내기 (몇 초)'),
      h('div', { class: 'mo-export-row' }, sel, tr, h('label', { class: 'check' }, fl, '발 고정'), h('label', { class: 'check' }, hl, '힐 보정'), btn,
        h('span', { class: 'field-note' }, '같은 보정은 덮어씁니다. 추정은 다시 하지 않습니다.')));
  }
  async function deleteClip(c) {
    const ok = await confirmDialog({
      title: '모션 클립 삭제', message: `${c.name} 클립을 지울까요?`,
      detail: '폴더째 output/.trash/motion/ 으로 옮깁니다 (Finder에서 되살릴 수 있음).', confirmText: '삭제', danger: true,
    });
    if (!ok) return;
    await api(`/api/motion/clips/${encodeURIComponent(c.name)}`, { method: 'DELETE' });
    toast(`휴지통으로 옮겼습니다: ${c.name}`, 'success');
    loadClips();
  }

  // ---------------------------------------------------------------- 미리보기: 원본 영상 + 3D 뼈대 (같은 시간축)
  function openPreview(c) {
    const withFbx = c.variants.filter((v) => v.fbx_url);
    let variant = withFbx[0];
    let player = null;
    let raf = 0;
    let closed = false;
    let lastT = -1;
    let lastFrame = -1;
    const video = h('video', { class: 'mo-pv-video', src: c.src_url, controls: true, muted: true, playsinline: true, preload: 'auto' });
    let clock = null; // 원본 영상이 없는 클립(가져오기·글로 만들기): 3D가 혼자 반복 재생 {t0, dur}
    const over = h('img', { class: 'mo-pv-over', alt: '추적 오버레이', hidden: true });
    const box3d = h('div', { class: 'mo-pv-3d' }, spinner('3D 불러오는 중…'));
    const overOn = h('input', { type: 'checkbox' });
    const sel = h('select', { class: 'select select-sm', 'aria-label': '보정' },
      withFbx.map((v) => h('option', { value: v.key }, vLabel(v))));
    sel.hidden = withFbx.length < 2;
    const body = h('div', {},
      h('div', { class: 'mo-pv' }, c.src_url ? h('div', { class: 'mo-pv-src' }, video, over) : null, box3d),
      h('div', { class: 'mo-pv-bar' }, sel, c.frames_url ? h('label', { class: 'check' }, overOn, '추적 오버레이 (추정한 몸을 원본에 겹친 그림)') : null,
        h('span', { class: 'field-note' }, c.src_url ? '오른쪽 3D는 왼쪽 영상의 시간을 따라갑니다(재생·멈춤·이동). 3D는 끌어서 돌려 볼 수 있습니다.'
          : '원본 영상이 없는 클립이라 3D만 반복 재생합니다. 끌어서 돌려 볼 수 있습니다.')));
    const modal = openModal({
      title: `미리보기 — ${c.name}`, body, size: 'xl', className: 'mo-preview-modal',
      onClose: () => {
        closed = true;
        cancelAnimationFrame(raf);
        video.pause();
        video.removeAttribute('src');
        if (player) player.dispose();
      },
    });
    function loop() {
      if (closed) return;
      const t = clock ? ((performance.now() / 1000 - clock.t0) % clock.dur) : video.currentTime;
      if (t !== lastT) {
        lastT = t;
        if (player) player.setTime(t);
        const i = Math.min(Math.round(t * (variant.fps || c.fps || 24)), (variant.frames || 1) - 1);
        if (overOn.checked && i !== lastFrame) {
          lastFrame = i;
          over.src = frameUrl(c.name, i);
        }
      }
      raf = requestAnimationFrame(loop);
    }
    async function load3d() {
      if (player) player.dispose();
      player = null;
      box3d.replaceChildren(spinner('3D 불러오는 중…'));
      try {
        const mod = await import('../viewer3d.js');
        if (closed) return;
        const p = await mod.createMotionPlayer(box3d);
        box3d.querySelector('.loading-row')?.remove();
        const info = await p.load(variant.fbx_url);
        if (closed) return p.dispose();
        if (!c.src_url) clock = { t0: performance.now() / 1000, dur: Math.max(0.1, info.duration) };
        player = p;
        lastT = -1;
      } catch (e) {
        console.error(e);
        box3d.replaceChildren(emptyState({ icon: '!', title: '3D를 불러오지 못했습니다', text: String(e.message || e) }));
      }
    }
    sel.addEventListener('change', () => { variant = withFbx.find((v) => v.key === sel.value) || withFbx[0]; load3d(); });
    overOn.addEventListener('change', () => { over.hidden = !overOn.checked; lastFrame = -1; lastT = -1; });
    over.addEventListener('error', () => { over.removeAttribute('src'); });
    load3d();
    loop();
    return modal;
  }

  // ---------------------------------------------------------------- 화면
  function mount(el) {
    el.innerHTML = `
      <div class="gen-layout mo-layout">
        <form class="panel gen-form" data-ref="form" novalidate autocomplete="off">
          <div class="panel-head">
            <h2 class="panel-title">새 모션 클립</h2>
            <div class="panel-tools">${helpLink('motion', '? 모션 만들기')}</div>
          </div>
          <p class="panel-sub">영상 속 <b>한 사람</b>의 동작을 Unity Humanoid 애니메이션(FBX)으로 만듭니다. 고정 카메라, 발까지 나오는 전신, 사람 키 700px 이상인 영상이 좋습니다.</p>
          <div class="field">
            <div class="field-label"><span class="label">영상</span>${tipIcon('motion_video')}</div>
            <div class="ex-drop mo-drop" data-ref="drop" role="button" tabindex="0" aria-label="영상 고르기 (끌어다 놓기·클릭)">
              <div class="ex-drop-ph">
                <div class="ex-drop-icon" aria-hidden="true">🎞</div>
                <div class="ex-drop-title">영상을 끌어다 놓거나 눌러서 고르기</div>
                <div class="ex-drop-text">mp4 · mov · m4v · mkv · webm · avi (최대 16GB). 원본 파일을 그대로 쓰세요 — 다시 압축한 파일은 손이 뭉개집니다.</div>
              </div>
              <div class="ex-drag-hint">여기에 놓기</div>
            </div>
            <input type="file" accept="video/*,.mkv,.avi" data-ref="file" hidden>
            <div data-ref="upload" hidden>
              <div class="progress"><div class="progress-bar" data-ref="upBar"></div></div>
              <div class="field-note" data-ref="upText"></div>
            </div>
          </div>
          <div data-ref="videoPart" hidden>
            <video class="mo-video" data-ref="video" controls playsinline muted preload="metadata"></video>
            <div class="field-note" data-ref="videoInfo"></div>
            <div class="field-note" data-ref="videoNote" hidden>이 브라우저에서 재생할 수 없는 형식입니다. 시작·길이는 숫자로 입력하세요 (아래 시작 프레임은 서버가 읽어서 보여 줍니다).</div>
            <div class="grid-2">
              <div class="field">
                <div class="field-label"><label for="mo-start">시작 (초)</label>${tipIcon('motion_segment')}</div>
                <div class="mo-row"><input type="number" id="mo-start" data-ref="start" min="0" step="0.1" value="0"><button type="button" class="btn btn-sm" data-ref="setStart">지금 위치</button></div>
              </div>
              <div class="field">
                <div class="field-label"><label for="mo-dur">길이 (초, 0 = 끝까지)</label></div>
                <div class="mo-row"><input type="number" id="mo-dur" data-ref="dur" min="0" step="0.1" value="0"><button type="button" class="btn btn-sm" data-ref="setEnd">지금 위치까지</button></div>
              </div>
            </div>
            <div class="field-note" data-ref="segNote"></div>
            <div class="field">
              <div class="field-label"><span class="label">따라갈 사람 (선택)</span>${tipIcon('motion_pick')}
                <span class="field-aside"><button type="button" class="btn btn-xs btn-ghost" data-ref="clearPick">고른 점 지우기</button></span></div>
              <div class="mo-pick" data-ref="pickBox"><img data-ref="pickImg" alt="시작 프레임 — 따라갈 사람을 누르세요"><span class="mo-marker" data-ref="marker" hidden></span></div>
              <div class="field-note" data-ref="pickNote"></div>
            </div>
          </div>
          <div class="field">
            <div class="field-label"><span class="label">떨림 보정</span>${tipIcon('motion_smooth')}</div>
            <div data-ref="smoothSlot"></div>
            <div class="field-note" data-ref="smoothNote"></div>
          </div>
          <div class="field">
            <div class="field-label"><span class="label">수평 이동</span></div>
            <div data-ref="travelSlot"></div>
            <div class="field-note">카메라가 움직인 영상이나 게임용 제자리 클립은 제자리로. Unity의 Bake Into Pose로는 수평 이동이 없어지지 않습니다.</div>
          </div>
          <div class="field">
            <div data-ref="footLockSlot"></div>
            <div class="field-note">디딘 발이 미끄러지면 켭니다. 디딘 동안 발을 제자리에 고정합니다 (파일 이름에 _footlock).</div>
          </div>
          <div class="field">
            <div data-ref="heelsSlot"></div>
            <div class="field-note">댄서가 하이힐을 신은 영상에 켭니다. 서 있는 발이 뒤꿈치를 든 만큼 발을 평평하게 펴고 몸을 그만큼 낮춥니다.</div>
          </div>
          <details class="fold">
            <summary>고급</summary>
            <div class="fold-body">
              <div class="field">
                <div class="field-label"><label for="mo-det">사람 다시 찾기 간격 (프레임)</label>${tipIcon('motion_det_every')}</div>
                <input type="number" id="mo-det" data-ref="det" min="0" max="120" step="1" value="8">
                <div class="field-note">여러 명이 나오면 8(기본). 혼자 나오면 0(첫 프레임에서만 찾기)이 조금 빠릅니다. 다시 찾는 프레임은 약 9초 걸립니다.</div>
              </div>
              <div class="field">
                <label for="mo-focal">카메라 초점 거리 (픽셀, 선택)</label>
                <input type="number" id="mo-focal" data-ref="focal" min="50" max="100000" step="0.1" placeholder="비우면 SAM 기본값 (화면 대각선)">
                <div class="field-note">체커보드로 잰 값(<code>python -m motion.camera</code>)을 넣으면 몸 크기·거리 추정이 정확해집니다. 비우면 화면 대각선(SAM 기본값)을 씁니다. 촬영 폴더의 takes.csv는 터미널(<code>scripts/motion.sh run</code>)에서만 읽습니다 — 올린 영상은 따로 복사되어 그 옆에 takes.csv가 없습니다.</div>
              </div>
            </div>
          </details>
          <fieldset class="mo-prov">
            <legend>출처 (필수) ${tipIcon('motion_provenance')}</legend>
            <p class="field-note">클립마다 기록해 등급(🟢/🟡/🔴)으로 표시만 합니다. 막지 않으며, 쓸지는 영상으로 만들 때 판단합니다.</p>
            <div class="grid-2">
              <div class="field">
                <div class="field-label"><label for="mo-source">원본 영상</label></div>
                <select id="mo-source" class="select" data-ref="source"><option value="">고르세요</option>${options(SOURCES)}</select>
              </div>
              <div class="field">
                <div class="field-label"><label for="mo-snote">원본 설명·링크</label></div>
                <input type="text" id="mo-snote" data-ref="snote" maxlength="300" placeholder="예: 직접 촬영 11/15 거실 / 공식 채널 URL">
              </div>
              <div class="field">
                <div class="field-label"><label for="mo-choreo">안무</label></div>
                <select id="mo-choreo" class="select" data-ref="choreo"><option value="">고르세요</option>${options(CHOREOS)}</select>
              </div>
              <div class="field">
                <div class="field-label"><label for="mo-cnote">안무 설명</label></div>
                <input type="text" id="mo-cnote" data-ref="cnote" maxlength="300" placeholder="예: ○○ 챌린지 (원작자) / 걷기">
              </div>
            </div>
            <div class="field">
              <div class="field-label"><label for="mo-reasons">추가 사유 (선택, 한 줄에 하나)</label></div>
              <textarea id="mo-reasons" data-ref="reasons" rows="2" placeholder="예: 출연자 동의 받음"></textarea>
            </div>
          </fieldset>
          <div class="field">
            <div class="field-label"><label for="mo-name">클립 이름</label>${tipIcon('motion_name')}</div>
            <input type="text" id="mo-name" data-ref="name" maxlength="60" spellcheck="false" autocapitalize="off" placeholder="예: walk_01">
            <div class="field-note" data-ref="nameNote"></div>
          </div>
          <div class="submit-bar">
            <div class="submit-info">
              <div class="eta" data-ref="eta"></div>
              <div class="guard-reason" data-ref="reason" hidden></div>
            </div>
            <button type="submit" class="btn btn-primary btn-lg" data-ref="submit">만들기</button>
          </div>
        </form>
        <div class="gen-side">
          <div data-ref="runSlot"></div>
          <section class="panel" data-ref="textPanel" hidden>
            <div class="panel-head"><h3 class="panel-title">글로 만들기 ${badge('🟡 시안용', 'warn').outerHTML}</h3></div>
            <div class="field-note">MoMask(글→모션)는 코드는 MIT지만 학습 데이터(AMASS)가 비상업이라 <b>시안용</b>입니다. 판매용 결과물에는
              직접 촬영 영상이나 라이선스를 확인한 파일을 쓰세요. 22관절(손가락·얼굴 없음), 최대 9.8초, 영어 문장만 알아듣습니다.</div>
            <div class="field"><label for="mo-tprompt">동작 (영어)</label>
              <input type="text" id="mo-tprompt" data-ref="tprompt" maxlength="300" placeholder="예: a person walks forward and waves with the right hand."></div>
            <div class="mo-row">
              <div class="field"><label for="mo-tsec">길이 (초, 0 = 자동)</label><input type="number" id="mo-tsec" data-ref="tsec" min="0" max="9.8" step="0.2" value="0"></div>
              <div class="field"><label for="mo-tseed">시드</label><input type="number" id="mo-tseed" data-ref="tseed" min="0" step="1" value="1"></div>
            </div>
            <div class="field"><label for="mo-tname">클립 이름</label>
              <input type="text" id="mo-tname" data-ref="tname" maxlength="60" spellcheck="false" autocapitalize="off" placeholder="예: draft_wave"></div>
            <button type="button" class="btn btn-primary" data-ref="tsubmit">시안 만들기 (약 30초)</button>
          </section>
          <section class="panel">
            <div class="panel-head"><h3 class="panel-title">파일 가져오기 (FBX·BVH)</h3></div>
            <div class="field-note">Mixamo·Rokoko·모션 라이브러리의 FBX·BVH를 이 파이프라인의 뼈 이름으로 바꿔 Unity용 FBX로 만듭니다(수 초).
              Y-up·cm 단위도 맞춥니다. 출처 등급은 아래에서 고른 출처로 정합니다.</div>
            <div class="field"><label for="mo-ifile">파일</label><input type="file" id="mo-ifile" data-ref="ifile" accept=".fbx,.bvh"></div>
            <div class="field"><label for="mo-isource">파일 출처</label>
              <select id="mo-isource" class="select" data-ref="isource"><option value="">고르세요</option>${options(SOURCES)}</select></div>
            <div class="field"><label for="mo-isnote">출처 설명 (사이트·약관·링크)</label>
              <input type="text" id="mo-isnote" data-ref="isnote" maxlength="300" placeholder="예: Mixamo (Adobe 약관: 게임·영상 상업 이용 가능)"></div>
            <div class="field"><label for="mo-ichoreo">안무</label>
              <select id="mo-ichoreo" class="select" data-ref="ichoreo"><option value="">고르세요</option>${options(CHOREOS)}</select></div>
            <div class="field"><label for="mo-icnote">안무·동작 이름</label>
              <input type="text" id="mo-icnote" data-ref="icnote" maxlength="300" placeholder="예: 걷기"></div>
            <div class="field"><label for="mo-iname">클립 이름</label>
              <input type="text" id="mo-iname" data-ref="iname" maxlength="60" spellcheck="false" autocapitalize="off" placeholder="예: mixamo_walk"></div>
            <button type="button" class="btn" data-ref="isubmit">가져오기</button>
          </section>
          <section class="panel">
            <div class="panel-head">
              <h3 class="panel-title">모션 클립</h3>
              <div class="panel-tools"><button type="button" class="btn btn-sm btn-ghost" data-ref="refresh">새로고침</button></div>
            </div>
            <div data-ref="clips"></div>
          </section>
        </div>
      </div>`;
    $ = refs(el);
    const opts = lsGet(OPTS_KEY, {}) || {};
    smooth = segPicker({ label: '떨림 보정', items: Object.entries(SMOOTH).map(([k, [t, d]]) => [k, t, d]), value: opts.smooth || 'light', onChange: () => { persist(); refresh(); } });
    $.smoothSlot.append(smooth.el);
    travel = segPicker({ label: '수평 이동', items: TRAVEL, value: opts.travel || (opts.in_place ? 'inplace' : 'root'), onChange: persist });
    $.travelSlot.append(travel.el);
    footLock = switchToggle({ id: 'mo-footlock', label: '발 고정 (발 미끄러짐 없애기)', value: !!opts.foot_lock, onChange: persist });
    $.footLockSlot.append(footLock.el);
    heels = switchToggle({ id: 'mo-heels', label: '힐 보정 (발 평평하게)', value: !!opts.heels, onChange: persist });
    $.heelsSlot.append(heels.el);
    if (opts.det !== undefined && opts.det !== '') $.det.value = opts.det;
    if (opts.focal) $.focal.value = opts.focal;
    if (SOURCES.some(([v]) => v === opts.source)) $.source.value = opts.source;
    if (CHOREOS.some(([v]) => v === opts.choreo)) $.choreo.value = opts.choreo;
    guard = guardButton($.submit, $.reason);

    $.drop.addEventListener('click', () => $.file.click());
    $.drop.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        $.file.click();
      }
    });
    $.file.addEventListener('change', () => { chooseFile($.file.files[0]); $.file.value = ''; });
    $.drop.addEventListener('dragover', (e) => { e.preventDefault(); $.drop.classList.add('is-dragover'); });
    $.drop.addEventListener('dragleave', () => $.drop.classList.remove('is-dragover'));
    $.drop.addEventListener('drop', (e) => {
      e.preventDefault();
      $.drop.classList.remove('is-dragover');
      chooseFile(e.dataTransfer.files[0]);
    });
    $.video.addEventListener('error', () => { if ($.video.getAttribute('src')) $.videoNote.hidden = false; });
    $.setStart.addEventListener('click', () => {
      $.start.value = $.video.currentTime.toFixed(2);
      startChanged();
    });
    $.setEnd.addEventListener('click', () => {
      const len = $.video.currentTime - segment().start;
      if (len <= 0) return toast('지금 위치가 시작보다 앞입니다. 영상을 시작 뒤로 옮기세요.', 'warn');
      $.dur.value = len.toFixed(2);
      refresh();
    });
    $.start.addEventListener('input', startChanged);
    $.dur.addEventListener('input', refresh);
    $.det.addEventListener('input', () => { persist(); refresh(); });
    $.pickImg.addEventListener('click', onPickClick);
    $.clearPick.addEventListener('click', () => {
      pick = null;
      $.marker.hidden = true;
      $.pickNote.textContent = '고른 점이 없습니다. 맨 왼쪽 사람을 따라갑니다.';
    });
    $.source.addEventListener('change', persist);
    $.choreo.addEventListener('change', persist);
    $.name.addEventListener('input', validName);
    $.form.addEventListener('submit', (e) => {
      e.preventDefault();
      safe(submit)();
    });
    $.refresh.addEventListener('click', loadClips);
    $.tsubmit.addEventListener('click', safe(submitText));
    $.isubmit.addEventListener('click', safe(submitImport));
    const showText = () => { $.textPanel.hidden = saleMode(); }; // 판매용 모드에서는 숨김 (서버도 거부)
    showText();
    on('settings', showText);

    on('motion', (st, prev) => {
      renderRun();
      refresh();
      if (!prev || prev.status !== st?.status || prev.stage !== st?.stage) loadClips();
    });
    on('tick', tick);
    refresh();
    loadClips();
  }

  return {
    id: 'motion',
    title: '모션',
    mount,
    show() {
      if ($) loadClips();
    },
    hide() {},
    isDirty: () => false,
  };
}
