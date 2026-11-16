# 풀 도트 게임 리소스 파이프라인 가이드 (`docs/GAME_RESOURCES.md`)

배교자(APOSTATE) 풀 도트 리소스 v1·v2·v3 제작 과정에서 검증된 규칙과 도구를 VN-Pipeline에 내장한 문서입니다.
PD가 AI 에이전트 없이 **VN Studio 웹 화면(`도트` 탭 › `풀 도트 게임 리소스`)** 또는 **`python3 vn.py px` 명령**만으로 일관된 품질의 게임 리소스를 만들고 검수할 수 있도록 구성되어 있습니다.

---

## 1. 한눈에 보는 전체 흐름 (End-to-End Flow)

1. **게임 아트 프로필 선택 (`profiles/<게임>.json`)**
   - 기준 해상도, PPU(Pixels Per Unit), 마스터 팔레트(hex), 테두리·빛 규칙, 캐릭터별 키·칸 크기·발 피벗·부착점(`attach` / `pieces`), "하지 말 것" 목록을 데이터로 읽습니다.
   - 첫 기본 프로필은 배교자 v3 기준인 [`profiles/apostate.json`](../profiles/apostate.json)([`profiles/apostate.hex`](../profiles/apostate.hex))입니다.
2. **디자인 잠금 (3면 기준도 생성)**
   - 캐릭터마다 정면·옆·뒤(`down`·`right`·`up`) 3면 기준 그림을 AI(WAI v17 + `SakuLike_ILXL` 도트 LoRA + Apache-2.0 `xinsir` OpenPose ControlNet 1.2)로 뽑고, **절대 바뀌면 안 되는 특징 목록(`must_keep`)**을 잠급니다.
   - 상업 이용이 금지된 `NoobAI-XL` 프리셋과 라이선스 표기가 없는 `noob_openpose`는 프로필이 자동으로 차단합니다.
3. **캐릭터 애니메이션 제작 (2가지 경로)**
   - **권장 — 부위 조립 레시피 (`vn.py px recipe`, `vnlib/pixelrecipe.py`)**: 36~64px 캐릭터는 기준 그림을 보고 머리·몸통·소품을 문자 지도(char-map)로, 팔다리·코트 자락을 굵은 선(`seg`)과 줄 명암(`span`)으로 그려 코드에서 프레임마다 조립합니다. 프레임 사이에 얼굴·옷 색·크기가 흔들리지 않고, 총 쥔 손 위치를 전 프레임에 고정할 수 있습니다.
   - **선택 — AI 포즈 줄 생성 + 후처리 (`vn.py pose row` → `prompt --cutout` → `vn.py px sprite`)**: 첫 칸에 서 있는 기준 프레임(`--base`)을 붙여 배율을 고정하고 PixelOE로 줄입니다. 단일 장식물(스테인드글라스 등)이나 큰 캐릭터·큰 자세 변화에만 쓰고, 작은 캐릭터의 걷기/달리기에는 쓰지 않습니다.
4. **후처리 및 자동 검증 (`vn.py px sprite`, `vn.py px validate`)**
   - **축소**: 비정수 비율 축소는 윤곽과 작은 장식(칼라·십자가)을 살리는 **PixelOE(contrast)**를 씁니다(LoRA의 8배 도트를 정확히 1/8로 줄일 때는 면적 평균 `box`도 동일).
   - **팔레트 고정**: 게임 전체(또는 캐릭터 전체)에 **하나의 마스터 팔레트**만 씁니다(Oklab 최근접 매핑). 프레임마다 따로 색을 양자화하면 옷 색이 깜빡입니다.
   - **1비트 알파 & 1px 테두리**: 반투명 픽셀을 없애고(알파 0 또는 255), 실루엣 바깥에 역할별 1px 테두리(목사는 먹빛 `#08080a`, 천사는 부위별 어두운 금빛 `#3e3018`)를 두릅니다.
   - **자동 검증기(`px validate`)**: 팔레트 밖의 색, 반투명 픽셀, 테두리 위반, 잘못된 칸 크기, **같은 캐릭터의 동작 사이에 움직인 피벗**, Unity JSON 계약 위반이 하나라도 있으면 실패(종료 코드 1) 처리합니다.
5. **Unity 내보내기 (`PixelArtImporter.cs` 계약)**
   - 시트 `.png`와 같은 이름의 `.json`을 함께 내보내며, Unity 임포터가 읽는 모든 필드(`frames[].frame`, `duration`, `meta.frameSize`, `meta.columns`, `meta.pivot`, `meta.pivotNormalized`, `meta.frameTags`, `meta.attach`)를 정확히 맞춥니다.
6. **이펙트 렌더 (`vn.py px fx`, `pixelfx` + T7 Node)**
   - 이펙트는 AI로 그리지 않고 `pixelfx`(MIT, 크레딧 필수) 코드(`profiles/<게임>_fx/*.js`)로 작성해 T7의 Node로 렌더한 뒤, 마스터 팔레트와 1비트 알파로 변환합니다.
   - 밝은 바닥에서 흰 연기·불티가 묻히지 않는지 **회색·밝은·어두운 바닥 대조 시트에서 최소 3번 렌더·검수**하며, 크기와 시간은 게임플레이 수치(폭발 반경 유닛 × PPU, 공격 예비 시간 등)에 맞춥니다.
7. **미리보기 · 타깃 해상도 목업 · 버전 비교 (`px preview`, `px mockup`, `px compare`)**
   - 모든 시트는 회색·밝은·어두운 배경 위에서 **1배(`_1x.png`)와 3배** 확대 대조 시트를 함께 만듭니다.
   - 타깃 해상도(`640×360` + 3배 `1920×1080`) 목업 합성기로 방 타일·벽·그림자·캐릭터·부착 소품·이펙트를 한 화면에 올려 비율과 가독성을 검수하고, 버전 비교 시트로 v1·v2·v3 변화를 나란히 확인합니다.
8. **출처 및 라이선스 자동 기록 (`px provenance`)**
   - 에셋마다 생성 모델·LoRA·ControlNet·시드·실행 명령·도구 버전을 JSON(`meta.provenance`, `provenance.json`)에 자동 기록하고, 배포용 `PROVENANCE.md`와 `CREDITS.md`를 생성합니다.

---

## 2. CLI 명령 요약 (`vn.py px`)

```bash
source /Volumes/T7/VN-Pipeline/scripts/env.sh
PY=/Volumes/T7/VN-Pipeline/ComfyUI/Installs/ComfyUI/standalone-env/bin/python

# 1) 게임 프로필 조회 및 팔레트(.hex / .png) 내보내기
$PY vn.py px profile apostate --export-hex out/palette.hex --export-png out/palette.png

# 2) 디자인 잠금용 3면(정면·옆·뒤) 기준 그림 생성 (--dry-run 이면 명령과 체크리스트만 확인)
$PY vn.py px turnaround --profile apostate --char pastor --seed 2001

# 3) 부위 조립 캐릭터 레시피 템플릿 생성 및 실행 (엔진 불필요)
$PY vn.py px recipe --init choir --profile apostate --out out/recipe_choir.py
$PY vn.py px recipe out/recipe_choir.py --out out/choir

# 4) AI로 그린 투명 한 줄 PNG → 실제 픽셀 시트 PNG + JSON + 1x/3x 대조 시트 + 자동 검수
$PY vn.py px sprite output/prompt/pastor_row.png --cells 3 --profile apostate --char pastor --out out/pastor_idle_down.png

# 5) 시트·스프라이트 규칙 및 Unity 계약 검수 (팔레트·1비트 알파·칸 크기·동작 간 피벗·attach)
$PY vn.py px validate out/choir --profile apostate --char choir

# 6) pixelfx 이펙트 렌더 (T7 Node + pixelfx → 마스터 팔레트·1비트 알파 시트 + 대조 시트)
$PY vn.py px fx profiles/apostate_fx --profile apostate --out out/effects

# 7) 대조 시트 / 640×360 목업 합성(+3배 확대본) / 버전 비교
$PY vn.py px preview out/choir/choir_hover_down.png --profile apostate --scale 3 --out out/choir_check.png
$PY vn.py px mockup out/choir --profile apostate --scale 3 --out out/mockup.png
$PY vn.py px compare v1=old/pastor.png:4 v3=new/pastor.png:6 --profile apostate --out out/compare.png

# 8) 출처(PROVENANCE.md) · 크레딧(CREDITS.md) 생성 및 모델 라이선스 확인
$PY vn.py px provenance out/choir --out-dir out/choir
$PY vn.py px provenance --check wai,SakuLike_ILXL.safetensors,controlnet-openpose-sdxl-1.0.safetensors,pixelfx
```

---

## 3. VN Studio 웹 화면에서 실행하는 법 (AI 에이전트 없이 단독 사용)

1. `./studio.sh --open` (또는 `VN Studio.app`)을 열고 상단 탭에서 **`도트`**로 이동합니다.
2. 상단 모드 스위치에서 **`풀 도트 게임 리소스 (프로필·시트·검수·이펙트)`**를 고릅니다.
3. **게임 프로필**(`배교자 APOSTATE`)을 고르면 해상도(`640×360`), PPU(`32`), 32색 마스터 팔레트, 빛·테두리 규칙, "하지 말 것" 14가지, 도구 및 라이선스 상태가 표시됩니다.
4. **1단계 (캐릭터·디자인 잠금·레시피)**: 캐릭터를 고르면 키·칸 크기·피벗·부착점과 디자인 잠금 체크리스트가 자동으로 채워집니다. **[디자인 잠금 3면 기준도 생성]**으로 AI 기준 그림을 뽑거나, **[부위 조립 레시피 생성·실행]**으로 코드 기반 시트를 즉시 생성·검수합니다.
5. **2단계 (`px sprite`)**: `output/` 아래의 투명 PNG 경로를 넣고 **[후처리 · Unity 시트 내보내기]**를 누르면 PixelOE 축소·팔레트 고정·발 정렬·Unity JSON·1x/3x 대조 시트·자동 검수가 한 번에 실행됩니다.
6. **3단계 (`px validate`)**: **[규칙 검수 실행]**으로 폴더 안 모든 시트의 팔레트·1비트 알파·칸·동작 간 피벗·`meta.attach` 계약을 검사합니다.
7. **4단계 (`pixelfx` · 목업 · 출처)**: **[이펙트 렌더 (pixelfx)]**, **[타깃 해상도 목업 합성]**, **[PROVENANCE · CREDITS 생성]** 버튼으로 이펙트 시트, `640×360`(`_x3`) 목업, 출처·크레딧 문서를 만들고 우측 패널에서 바로 확인합니다.

---

## 4. Unity 내보내기 계약 (`PixelArtImporter.cs` 호환 명세)

시트마다 `<이름>.png`와 `<이름>.json`을 같은 폴더에 둡니다. 다른 Unity 프로젝트에서도 아래 계약을 그대로 읽는 `AssetPostprocessor`를 쓰면 `.meta`를 손으로 만지지 않고 덮어쓰기만으로 자동 임포트됩니다.

```json
{
 "frames": [
  {
   "filename": "pastor_run_right 0",
   "frame": {"x": 0, "y": 0, "w": 64, "h": 64},
   "sourceSize": {"w": 64, "h": 64},
   "duration": 60
  }
 ],
 "meta": {
  "image": "pastor_run_right.png",
  "size": {"w": 384, "h": 64},
  "frameSize": [64, 64],
  "pivot": [32, 56],
  "pivotNormalized": [0.5, 0.125],
  "columns": 6,
  "frameTags": [
   {"name": "run_right", "from": 0, "to": 5, "loop": true}
  ],
  "attach": {
   "hand": [36, 34],
   "mouth": [[36, 15], [36, 16], [36, 14], [36, 15], [36, 16], [36, 14]]
  },
  "attachFromPivot": {
   "hand": [4, 22],
   "mouth": [[4, 41], [4, 40], [4, 42], [4, 41], [4, 40], [4, 42]]
  },
  "pieces": {
   "revolver": {"sprite": "revolver", "at": "hand", "pivot": [2, 6], "muzzleFromGrip": [9, 3], "behindBody": false},
   "ember": {"sprite": "cigarette_ember", "at": "mouth", "pivot": [0, 2]}
  }
 }
}
```

### 계약 핵심 주의사항
- **Unity 엔진 설정**: Texture Type `Sprite`, Filter Mode `Point`, Compression `None`, Pixels Per Unit = 프로필의 `ppu`(배교자는 `32`), Mip Map 끔.
- **`meta.pivot` vs `meta.pivotNormalized`**: `meta.pivot`은 칸 왼쪽 위 기준 픽셀 `[px, py]`(발 바닥선 중심)이고, `meta.pivotNormalized`는 Unity Sprite 규격(왼쪽 아래 원점, `[px / w, 1 - py / h]`)입니다.
- **한 캐릭터의 모든 동작 시트는 반드시 같은 `frameSize`와 같은 `pivot`을 써야 합니다.** 동작마다 피벗이 다르면 애니메이션 전환 때 캐릭터가 순간이동하듯 튐(`px validate`가 자동 차단). 단, 같은 캐릭터 폴더 안에 들어 있는 부속 소품·무기·부착물(예: `Pastor/cigarette_ember.png`, `Pastor/revolver.png`, `Guardian/shield_*.png`)은 캐릭터 동작 시트와 칸 크기·피벗이 다르므로 `px validate`가 소품은 자체 규격(팔레트·1비트 알파·자체 JSON)으로 따로 검수하고, 동작 간 일관성(`frameSize`·`pivot`)은 해당 캐릭터의 애니메이션 시트끼리만 비교합니다.
- **9-슬라이스(Nine-Slice) UI 패널 계약 (`meta.nineSlice`)**: 늘여서 쓰는 UI 패널·게이지 시트는 JSON의 `meta.nineSlice`에 `[left, bottom, right, top]`(음이 아닌 정수 픽셀 4개, Unity `SpriteRect.border` 순서)을 기록합니다. `px validate`가 테두리 합(`left + right <= w`, `bottom + top <= h`)을 자동 검증하며, `vnlib.pixelpost.nine_slice(im, border, size)`와 `compose_mockup`에서 동일하게 읽습니다.
- **`meta.attach`에는 점(`[x, y]` 또는 프레임별 `([x, y] | null)` 목록)만 넣어야 합니다.** `PixelArtImporter.cs`는 `meta.attach`의 모든 속성을 좌표로 파싱해 피벗 기준 유닛(`(x - px) / PPU, (py - y) / PPU`)으로 변환합니다. 조각 스프라이트 정보나 부유 높이를 `meta.attach` 안에 넣으면 임포터가 멈추므로 반드시 `meta.pieces`, `meta.hover`, `meta.attachFromPivot`으로 분리합니다(`vnlib.pixelpost.attach_meta`와 `px validate`가 이를 강제함).

---

## 5. 실측에서 확인된 실패 사례와 규칙의 이유 (Known Failures)

| 실패했던 시도 | 무엇이 깨졌는가 (원인) | 파이프라인에 반영된 해결책 |
|---|---|---|
| **36~64px 캐릭터 걷기·달리기 줄을 AI로 통째로 생성 (3회 실패)** | ① v1 걷기 7칸(`--cell 288`, 48도트→38px, 1.26:1 축소): 긴 코트가 다리를 가리고 비정수 축소가 겹쳐 걸음이 아니라 옷자락 자글거림(노이즈)으로 보임.<br>② v2 SD 달리기 7칸: 7칸이 거의 같은 자세로 생성됨.<br>③ 처음부터 40px 크기로 생성: 옆모습에서 도트 화풍이 풀리고 어두운 옷이 뭉개짐. | AI는 **크게 그려 2:1 안팎으로 줄이는 3면 기준 디자인 잠금**에만 쓰고, 작은 캐릭터의 동작 시트는 **부위 조립 레시피(`vnlib/pixelrecipe.py`)**로 코드에서 부위를 움직여 그림. |
| **7등신 기본 뼈대에 `chibi` 태그만 붙임 (v1)** | ControlNet 뼈대 비율이 프롬프트 태그를 이겨 마른 6등신으로 나옴. | SD(2~4등신) 비율이 필요할 때는 `vn.py pose row --heads 2.4`처럼 **뼈대 자체의 머리·몸통 비율**을 바꿈. |
| **SD 비율(v2)과 둥근 가면이 느와르 분위기를 망침** | 머리가 키의 40%를 차지하고 눈·입을 그리거나 가면 눈구멍을 짧게/세로로 뚫으면 이모티콘(`:|`, `-_-`, `T_T`)이나 귀여운 마스코트로 읽힘. | 프로필에 **하지 말 것(Do Not) 14가지**를 명시: 5~6등신, 얼굴은 눈·입 없이 눈두덩 그늘 한 줄(`skin1`), 가면은 가장자리까지 트인 가로 눈구멍과 뾰족한 두건, 몸 흔들림은 ±1px로 제한. |
| **비정수 축소에서 면적 평균(Area-average) 사용** | 141px 인물을 40px로 줄일 때 면적 평균은 흐리고 최근접(Nearest)은 지저분해 칼라·십자가가 사라짐. | 비정수 축소는 **PixelOE(`contrast`)**를 기본으로 사용. (LoRA의 8배 도트를 정확히 1/8로 줄일 때만 면적 평균 `box` 허용) |
| **프레임마다 따로 색상 양자화(Quantize)** | 프레임마다 선택되는 대표 색이 조금씩 달라져 애니메이션 재생 시 옷과 얼굴 색이 깜빡임. | 게임 전체에 **고정 마스터 팔레트 1개**만 두고 Oklab 거리로 매핑하며, `px validate`가 팔레트 밖의 색을 실패 처리. |
| **밝은 천국 바닥에서 흰 불티·연기가 안 보임** | 검은 배경에서만 이펙트를 보고 만들었더니 밝은 대리석 바닥(`#ccd0d1`) 위에서 흰 연기가 사라짐. | 모든 프리뷰(`px preview`, `px fx`)를 **회색·밝은 바닥·어두운 바닥 3종 배경**에서 **1배와 3배**로 뽑아 최소 3번 검수. 흰색은 진한 불씨·어두운 재색 테두리 안쪽에만 배치. |
| **`meta.attach`에 조각 정보를 함께 넣음 (v3 초기)** | `PixelArtImporter.cs`가 점이 아닌 값을 좌표로 읽으려다 임포트 중단. | `attach_meta()`가 `meta.attach`에는 점만 남기고 `meta.attachFromPivot`, `meta.pieces`, `meta.hover`로 분리하며 `px validate`가 계약 위반을 차단. |
| **수호천사 고깔 두건+눈구멍 가면이 KKK 두건·카피로테로 오독 (v3 → v3.1)** | 흰 고깔 두건에 눈구멍만 뚫은 실루엣이 서구권에서 KKK 두건이나 세마나 산타 카피로테로 읽힘. | v3.1에서 고깔 두건과 눈구멍을 폐기하고, 후광 아래 평평한 정수리에서 가슴까지 곧게 흘러내리는 **전면 안면 베일(면사포·수의 천)**로 교체(`do_not` 및 디자인 잠금에 반영). |
| **캐릭터 폴더 전체에 `px validate` 실행 시 소품 때문에 오탐 실패** | `Pastor/` 안의 `cigarette_ember.png`(5×4)·`revolver.png`(12×9 단장)까지 목사 본체(64×64)와 피벗·칸 크기를 비교해 실패 처리됨. | `validate_character_sheets`가 `pieces` 및 비동작 소품 시트·단장 스프라이트를 자동 분리해 자체 규격으로 검수하고, 동작 간 `frameSize`·`pivot` 일관성은 해당 캐릭터의 동작 시트끼리만 비교하도록 수정. |
| **`vn.py px recipe` 실행 시 `subprocess` 미임포트 오류 및 `px compare` 다중 시트 비교 한계** | `vn.py` 상단에 `subprocess`가 빠져 `px recipe <스크립트.py>` 실행이 멈추고, `px compare`가 시트 1개 단위만 비교 가능했음. | `vn.py`에 `subprocess`를 임포트하고, `px compare`가 `+`로 이어 붙인 다중 시트 및 `#0,2` 프레임 인덱스(`repo@rev:path.png#0,2`)를 지원하도록 개선. |

---

## 6. 모델·도구 라이선스 판정 규칙

| 항목 | 판정 | 상업용 게임 사용 | 이유 및 주의사항 |
|---|---|---|---|
| `waiIllustriousSDXL_v170.safetensors` (`wai`) | **OK** | 가능 | Civitai 표기상 생성 이미지 상업 이용 허용(모델 자체 재판매 불가). 기반 Illustrious-XL 라이선스 원문은 출시 전 확인 권장. |
| `SakuLike_ILXL.safetensors` (도트 LoRA) | **회색 지대 (기록)** | 가능 (기록 유지) | Civitai 표기상 결과물 판매 허용·크레딧 불필요. 단, 학습 자료가 특정 작가(`sakuemonq`) 화풍 LoRA로 생성한 AI 그림이므로 차단하지 않고 `PROVENANCE.md`에 기록. |
| `controlnet-openpose-sdxl-1.0.safetensors` (xinsir) | **OK** | 가능 | `Apache-2.0`. 상업용 에셋의 포즈 제어 기본값(권장 강도 1.2). |
| `NoobAI-XL` (`noob`, `noob-hq`, `noob-eps`) | **금지 (차단)** | **절대 불가** | 생성 결과물을 포함해 모든 상업적 이용 금지. `commercial: true` 프로필에서 자동 차단. |
| `noob_openpose.safetensors` | **금지 (차단)** | **절대 불가** | 저장소에 라이선스 표기가 없으며 NoobAI 팀 모델이므로 비상업 간주. 자동 차단. |
| `birefnet.safetensors` (BiRefNet) | **OK** | 가능 | 원 저장소 `MIT`. 배경 제거(`--cutout`)에 사용. |
| `PixelOE` | **OK** | 가능 | `Apache-2.0`. 윤곽선 보존 축소. |
| `pixelfx` | **크레딧 필수** | 가능 (크레딧 표기) | `MIT` (© 2026 Patch, © 2026 Hugo Duprez). 게임 크레딧 화면·배포물에 MIT 라이선스 전문 표기 필수(`CREDITS.md` 자동 생성). **저장소의 글꼴 `"Patch Pixel"`은 MIT 밖이므로 절대 사용 금지.** |
| `Galmuri` (`Galmuri7/9/11/14.ttf`) | **라이선스 포함 필수** | 가능 (OFL 1.1 전문 포함) | `SIL Open Font License 1.1` (© 2019–2025 Lee Minseo, `github.com/quiple/galmuri`). 상업용 게임 임베딩·배포 허용(폰트 파일 단독 유료 판매만 금지, `Assets/Art/Fonts/OFL.txt` 동봉 및 크레딧 표기). |

---

## 7. 운영 규칙 (Mac & T7 외장 SSD)

- **GPU 공유 시 생성 시간 증가**: 같은 Mac에서 다른 GPU 작업(모션 추정 등)이 함께 돌면 평소 약 2분 걸리던 생성이 **4~8분**으로 늘어납니다. 생성 전에 Studio 상단 바의 큐 상태나 다른 프로세스를 확인하세요.
- **Mac 내장 디스크 오염 금지**: 모든 가상환경, 모델, Node, `pixelfx`, `PixelOE`, 캐시(`HF_HOME`, `TORCH_HOME`, `TMPDIR`)는 외장 SSD **T7** 안에만 둡니다(`source /Volumes/T7/VN-Pipeline/scripts/env.sh`). Homebrew, `~/.cache`, `~/.local`, `/Applications`에 설치하지 않습니다.
- **공유 체크아웃 보호 (Worktree 사용)**: `/Volumes/T7/VN-Pipeline` 본 폴더는 다른 작업(모션 등)이 `main` 브랜치에서 쓰고 있으므로 브랜치를 바꾸지 말고, 별도 작업 트리(`/Volumes/T7/VN-Pipeline-pixel`)에서 큰 폴더(`models`, `envs`, `ComfyUI`, `input`, `output`, `user`)를 심볼릭 링크해 작업합니다.

---

## 8. 아직 사람(PD)이나 AI 에이전트가 필요한 단계와 이유

VN-Pipeline과 VN Studio가 **프로필 강제, 3면 기준도 생성, 후처리(PixelOE·팔레트·1비트 알파·정렬), 기존 레시피/이펙트 실행, Unity JSON 계약 검수, 1x/3x 대조 시트·목업 생성, 출처·크레딧 문서화**를 자동화했지만, 아래 단계는 여전히 사람(PD) 또는 코딩 에이전트의 판단·작성이 필요합니다.

1. **새 게임의 아트 프로필 첫 설계 및 톤/장르 결정 (사람 PD)**
   - **이유**: 기준 해상도(`640×360` vs `960×540`), PPU, 32색 마스터 팔레트의 색감, "하지 말 것(느와르 vs 캐주얼)"은 게임의 기획 의도와 카메라 시야(한 화면에 몇 유닛이 보이는가)에서 나오는 결정이므로 도구가 대신 정할 수 없습니다.
2. **디자인 잠금 채택 및 작은 해상도에서의 인상 판정 (사람 PD)**
   - **이유**: AI가 뽑은 3면 기준도 중 어느 시드를 잠글지, 그리고 36~68px 크기에서 5~9px짜리 얼굴·가면이 "섬뜩한 석상"으로 읽히는지 "웃는 이모티콘(`-_-`, `T_T`)"이나 "왕관"으로 오독되는지는 사람의 눈으로 1배·3배 대조 시트를 보고 판정해야 합니다.
3. **새 캐릭터의 고유 부위 문자 지도(char-map)와 신규 동작 레시피 코드 작성 (사람 아티스트 또는 AI 에이전트)**
   - **이유**: `vn.py px recipe --init <캐릭터>`가 칸·피벗·팔레트·부착점·검수가 완비된 파이썬 스크립트 골격을 생성해 주지만,36~64px에서 AI 줄 생성이 깨지는 한계 때문에 캐릭터 고유의 실루엣(예: 세라핌의 6장 날개, 심판관의 예복)과 특수 동작(무기 궤적, 무릎 꿇고 멈추는 죽음 연출 등)은 사람이나 AI 에이전트가 기준 그림을 보며 문자 지도와 좌표를 수정해야 합니다.
4. **새로운 이펙트(`.js`) 드로잉 알고리즘 작성 및 3회 시각 검수 (사람 또는 AI 에이전트)**
   - **이유**: 이미 작성된 이펙트(`profiles/apostate_fx/*.js`)를 새 팔레트로 다시 뽑는 것은 Studio 버튼 하나로 끝나지만, 게임에 새로 추가되는 보스 패턴·스킬의 모양을 `pixelfx` 코드로 처음 짜고 밝은/어두운 바닥 대조 시트를 보며 3번 이상 다듬는 일은 시각적 판단과 코드 수정이 필요합니다.
5. **Unity 에디터 임포트 갱신 및 실제 플레이 감각 검증 (사람 PD)**
   - **이유**: 파이프라인은 `PixelArtImporter.cs` 계약에 맞는 PNG+JSON과 수치(보폭 12.5px = 60ms, 공격 예비 0.5초, 폭발 반경 96px)를 정확히 내보내지만, Unity 에디터에서 `.meta`와 `Resources/PixelArt.asset`을 갱신한 뒤 실제 조준 회전·충돌 판정·타격감이 자연스러운지는 Unity에서 직접 실행해 확인해야 합니다.
6. **출시 전 최종 라이선스·스토어 정책 판단 (사람 PD)**
   - **이유**: 파이프라인이 비상업 모델(`NoobAI`, `noob_openpose`)을 자동 차단하고 회색 지대(`SakuLike_ILXL`)와 필수 크레딧(`pixelfx`)을 문서화하지만, 회색 지대 LoRA를 최종 상업 빌드에 포함할지 여부와 Steam 등 스토어의 AI 생성물 공시 문구 작성은 PD가 최종 결정해야 합니다.
