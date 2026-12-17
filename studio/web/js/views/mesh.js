// 3D 탭: 그림 한 장 → 3D 메시(GLB) 시안 (TripoSR, studio/mesh.py). 미리보기는 프롬프트 추출 탭과 같은 viewer3d.js.
import { h, refs } from '../util.js';
import { toast, withBusy, emptyState, spinner, openModal } from '../ui.js';
import { api } from '../api.js';
import { store } from '../store.js';

const NAME_RE = /^[\p{L}\p{N}_][\p{L}\p{N}_.-]{0,59}$/u; // 서버(studio/mesh.py NAME_RE)와 같은 규칙

export function createMeshView() {
  let $ = null;

  async function load() {
    const d = await api('/api/mesh', { silent: true }).catch(() => null);
    if (!d) return $.list.replaceChildren(emptyState({ icon: '!', title: '목록을 불러오지 못했습니다' }));
    $.unavailable.hidden = d.available;
    $.submit.disabled = !d.available;
    if (!d.items.length) {
      return $.list.replaceChildren(emptyState({ icon: '🧊', title: '아직 만든 3D가 없습니다', text: '왼쪽에서 그림을 고르고 [3D 만들기]를 누르세요.' }));
    }
    $.list.replaceChildren(...d.items.map(card));
  }

  function card(it) {
    const m = it.meta || {};
    const sec = m.seconds ? Object.values(m.seconds).reduce((a, b) => a + b, 0) : null;
    return h('article', { class: 'mesh-card' },
      it.input_url ? h('img', { class: 'mesh-thumb', src: it.input_url, alt: `${it.name} 입력 그림`, loading: 'lazy' }) : null,
      h('div', { class: 'mesh-info' },
        h('strong', {}, it.name),
        h('div', { class: 'field-note' }, [it.project && `게임 ${it.project}`, m.faces && `면 ${m.faces.toLocaleString()}개`,
          sec && `${Math.round(sec)}초 (${m.device})`, m.created].filter(Boolean).join(' · ')),
        h('div', { class: 'mo-actions' },
          h('button', { type: 'button', class: 'btn btn-sm btn-primary', onclick: () => preview(it) }, '3D 보기'),
          h('a', { class: 'btn btn-sm', href: it.glb_url, download: `${it.name}.glb` }, 'GLB 받기'))));
  }

  function preview(it) {
    const box = h('div', { class: 'mesh-viewer' }, spinner('3D 불러오는 중…'));
    let viewer = null;
    let closed = false;
    openModal({ title: `3D — ${it.name}`, body: box, size: 'xl', onClose: () => { closed = true; viewer?.dispose(); } });
    (async () => {
      try {
        const mod = await import('../viewer3d.js');
        const blob = await (await fetch(it.glb_url, { cache: 'no-store' })).blob();
        if (closed) return;
        box.replaceChildren();
        viewer = await mod.createViewer(box);
        await viewer.load([new File([blob], `${it.name}.glb`)]);
        if (closed) viewer.dispose();
      } catch (e) {
        console.error(e);
        box.replaceChildren(emptyState({ icon: '!', title: '3D를 불러오지 못했습니다', text: String(e.message || e) }));
      }
    })();
  }

  async function submit() {
    const file = $.file.files[0];
    const name = $.name.value.trim();
    if (!file) return toast('그림(PNG·JPG·WEBP)을 고르세요.', 'warn');
    if (!NAME_RE.test(name)) {
      $.name.focus();
      return toast('이름은 글자·숫자·_ . - 만 쓸 수 있습니다.', 'warn');
    }
    const fd = new FormData();
    fd.append('name', name);
    fd.append('project', store.project || '');
    fd.append('image', file);
    const res = await withBusy($.submit, () => api('/api/mesh', { method: 'POST', body: fd, timeout: 960000 }).catch(() => null));
    if (!res) return;
    toast(`3D를 만들었습니다: ${res.message}`, 'success');
    $.name.value = '';
    load();
  }

  function mount(el) {
    el.innerHTML = `
      <div class="gen-layout">
        <section class="panel gen-form">
          <div class="panel-head"><h3 class="panel-title">그림 → 3D 시안</h3></div>
          <div class="field-note">그림 한 장으로 3D 형태(GLB, 꼭짓점 색)를 만듭니다. TripoSR(코드·가중치 MIT)를 이 Mac에서 돌리며 약 1분 걸립니다.
            배경은 자동으로 지웁니다. 뼈대·텍스처가 없는 <b>형태 참고·시안용</b>입니다. 소품·캐릭터 하나가 가운데 크게 있는 그림이 잘 됩니다.</div>
          <div class="field-note" data-ref="unavailable" hidden>TripoSR가 설치되어 있지 않습니다 (envs/triposr). README 「이미지 → 3D」를 보세요.</div>
          <div class="field"><label for="mesh-file">그림</label><input type="file" id="mesh-file" data-ref="file" accept=".png,.jpg,.jpeg,.webp"></div>
          <div class="field"><label for="mesh-name">이름</label>
            <input type="text" id="mesh-name" data-ref="name" maxlength="60" spellcheck="false" autocapitalize="off" placeholder="예: chair_01"></div>
          <div class="field-note">저장 위치: output/[게임/]models3d/이름.glb (위 게임 선택을 따름). 이미지·모션 작업이 끝난 뒤 시작합니다.</div>
          <button type="button" class="btn btn-primary btn-lg" data-ref="submit">3D 만들기</button>
        </section>
        <section class="panel">
          <div class="panel-head"><h3 class="panel-title">만든 3D</h3>
            <div class="panel-tools"><button type="button" class="btn btn-sm btn-ghost" data-ref="refresh">새로고침</button></div></div>
          <div data-ref="list"></div>
        </section>
      </div>`;
    $ = refs(el);
    $.submit.addEventListener('click', () => submit());
    $.refresh.addEventListener('click', load);
    load();
  }

  return { id: 'mesh', title: '3D', mount, show() { if ($) load(); }, hide() {}, isDirty: () => false };
}
