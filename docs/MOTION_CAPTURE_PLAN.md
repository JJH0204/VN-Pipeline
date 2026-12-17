# 모션 캡처 파이프라인 구현 계획 (영상·이미지 → 3D 애니메이션)

작성 2026-11-13. 근거 자료조사: Google Doc「영상·이미지 → 3D 애니메이션(모션 캡처) 자료조사 (2026-11)」
(Drive `AI 자료조사`, https://docs.google.com/document/d/1tSTy7QnD7oo2oIANynEoLA_GR894Q0gO1v7UjgVc1ko/edit).
상태: **계획 단계. 0단계 결정·검증 전에는 구현하지 않는다.**

## 확정된 결정 (2026-11-13)

- **라이선스**: 해석이 갈리는(회색지대) 모델·데이터도 쓴다.
- **출처는 표기만 한다**: 클립마다 출처와 등급을 기록하고 보여 준다. 내보내기를 막거나 확인 창을 띄우지 않는다. 쓸 수 있는지는 **영상으로 만들 때** 판단한다(4단계 「영상 제작 시 확인할 것」).
- **영상은 Unity에서 만든다**: 애니메이션 FBX를 Unity로 가져와 영상으로 만든다. VN-Pipeline은 FBX와 출처 정보까지 만들고, Studio 안에 SNS 렌더 기능은 넣지 않는다.
- **리소스 제작 도구는 전부 T7에 둔다**: T7을 빼면 Mac은 깨끗해야 한다. `scripts/env.sh`(bash·zsh)를 먼저 읽으면 다음이 모두 `envs/`(gitignored) 아래로 간다.
  - uv 실행 파일 `envs/bin/uv`, uv가 받은 Python `envs/python`, 패키지 캐시 `envs/cache/uv`
  - HF 로그인·캐시 `envs/cache/huggingface`, torch·CLIP·matplotlib 캐시
  - Blender 사용자 폴더 `envs/cache/blender`

  모든 모션 스크립트와 Studio의 모션 하위 프로세스는 이 파일의 환경 변수로 실행한다.
  - **Blender는 반드시 `scripts/blender.sh`로 부른다.** macOS Blender는 사용자 폴더 설정과 상관없이 `~/.thumbnails`를 만들어서, 이 스크립트가 HOME을 `envs/home`으로 돌린다. Studio는 `scripts/motion.sh`를 부르고, 그 안의 변환이 이 스크립트를 쓴다(Blender 위치를 바꿀 때는 환경 변수 `VN_BLENDER`).
  - **잠금 파일로 환경을 다시 만들 때**는 `uv pip install --no-deps --no-sources -r <lock>`로 설치하고, detectron2만 `--no-build-isolation`으로 따로 넣는다. MoGe의 pyproject가 torch를 CUDA 전용 저장소로 고정하고, 리눅스 전용 의존성(triton)을 선언하기 때문이었다(MoGe는 2026-12-17에 잠금 파일에서 뺐다).
  - 2026-11-13 정리 완료: Mac의 `~/.cache/{uv,huggingface,torch,clip}`, `~/.local/share/uv`, Homebrew uv, Blender·Unity가 만든 폴더와 설정을 지웠다. MoMask·SAM 환경은 T7 Python으로 다시 만들어 같은 결과를 확인했다.

  Unity 임포트 검증은 forge에서 한다. Mac Unity는 `~/Library`에 캐시를 남기기 때문이다.
- **Blender**: Mac의 T7에 둔다. `/Volumes/T7/Applications/Blender.app`(5.1.2, 2026-05-19 빌드)이 이미 설치되어 있다. 2026-11-13에 헤드리스 BVH → FBX 변환을 확인했다(`bvh_to_fbx.py`, 1.4초, 기존 출력과 같은 크기). forge는 5.2이므로 버전을 맞추려면 5.2.4 LTS를 같은 위치에 따로 둔다(선택).

## 목표

영상·이미지·프레임 시퀀스에서 사람 동작을 인식해 3D 캐릭터 애니메이션으로 만든다.

1. **VN-Pipeline의 결과물**: Unity Humanoid FBX 클립 + BVH + 출처 정보(`<이름>.motion.json`). 어떤 Humanoid 캐릭터에도 Unity가 재타겟한다.
2. **쓰는 곳**: 게임 안 애니메이션, 그리고 Unity에서 만드는 SNS 홍보 영상(9:16 숏폼). 영상 제작은 Unity 쪽 작업이다.

## 조사에서 나온 제약

- **영상 → 모션 오픈 모델은 대부분 비상업이다.**
  - 명시적 비상업: GVHMR, ExMR, PromptHMR, GENMO, NLF 가중치, Multi-HMR, TokenHMR, SMPLer-X.
  - 코드는 MIT지만 SMPL 인체 모델(비상업)과 비상업 학습 데이터(AMASS·BEDLAM)에 기대는 것: WHAM, TRAM, 4DHumans. 이들이 회색지대다.
- **문구상 상업 사용이 막히지 않는 것은 SAM 3D Body(SAM License) + MHR(Apache-2.0) 조합이다.** 단일 이미지 모델이라 프레임마다 따로 추정한다. 흔들림이 생기고 루트(이동) 궤적이 없다. 학습 데이터 라이선스는 아직 확인하지 못했다.
- **기존 텍스트→모션**
  - **HY-Motion 1.0**은 해석의 문제가 아니다. 라이선스가 적용 지역에서 한국을 명시적으로 뺀다. 원문: "THIS LICENSE AGREEMENT DOES NOT APPLY IN THE EUROPEAN UNION, UNITED KINGDOM AND SOUTH KOREA" (HF `tencent/HY-Motion-1.0/LICENSE.txt`, 2026-11-13 확인).
  - **MoMask**는 코드가 MIT이고 학습 데이터 HumanML3D는 AMASS(비상업)에서 나왔다.
- **남의 영상은 원본 권리 문제가 따로 있다.** 영상 저작권과 플랫폼 약관, 출연자 퍼블리시티, 안무 저작권이 얽힌다. 홍보 영상이면 음원(챌린지 곡) 권리도 따로 걸린다. TikTok 비즈니스 계정은 상업 음악 라이브러리(CML)만 쓸 수 있다.
- **장비**
  - Mac(M4 Pro 24GB, MPS): CUDA와 ffmpeg가 없다. Blender는 T7에 있고, Unity Editor도 T7에 있다. 통합 메모리는 ComfyUI(SDXL)와 같이 쓴다.
  - forge: RTX 2060 6GB(CUDA), Blender 5.2, Unity 6000.3.
- **Studio 규칙** (docs/STUDIO_SPEC.md): 엔진 Python에 pip로 설치하면 안 된다. 그래서 모션 추정은 **별도 Python 환경을 하위 프로세스로** 돌린다.

## 출처 표기

클립마다 출처를 기록하고 등급으로 표기한다. **막거나 묻지 않는다.** 판단은 영상 제작 단계에서 한다.

등급은 세 축에서 매기고, 표기하는 최종 등급은 **셋 중 가장 나쁜 쪽**이다.

1. **도구 축**: 추정기, 인체 모델, 라이브러리, 서비스
2. **원본 축**: 누가 찍은 영상인가
3. **안무 축**: 누구의 안무인가. 직접 찍었어도 챌린지 안무를 따라 했으면 🟡이다.

| 등급 | 뜻 | 도구 축 예 | 원본 축 예 | 안무 축 예 |
|---|---|---|---|---|
| 🟢 문구상 문제 없음 | 상업·광고 사용을 막는 조항이 없음 | SAM 3D Body+MHR(학습 데이터 미확인 메모 포함), 직접 만든 키프레임, Mixamo(FAQ 기준), Rokoko 유료(약관 확인 후) | 직접 촬영(출연자 동의), 직접 만든 Wan 영상 | 자체 안무, 안무 아님(걷기·공격 등) |
| 🟡 확인 필요 | 문구가 결론을 내지 않는 회색지대 | WHAM, TRAM, 4DHumans(MIT 코드 + SMPL·비상업 데이터), MoMask(MIT + AMASS 파생), CMU mocap(조건 불명확) | 남의 영상, 출처 불명 영상 | 남의 안무(챌린지, K-pop 등) |
| 🔴 명시적 제한 | 상업 금지나 한국 제외가 명시됨 | GVHMR, ExMR, PromptHMR, GENMO, NLF 가중치, HY-Motion(한국 제외), Bandai Namco 데이터셋(NC) | 이용 금지가 명시된 영상 | 이용 금지가 명시된 안무 |

- **등급표는 한 곳에서 관리한다.** `config/motion_licenses.json`(git 추적). 항목마다 다음을 담는다.
  - `level`: ok / check / no
  - `summary`: 한국어 한 줄 요약
  - `clause`: 핵심 조문 원문 인용
  - `url`, `checked`(확인 날짜)

  라이선스가 바뀌면 이 파일만 고치면 된다.
- **클립 출처 정보**: `output/motion/<이름>/<이름>.motion.json`
  ```json
  {
    "source": {"type": "own|ai_video|third_party|library|service|unknown", "note": "원본 설명·링크"},
    "choreography": {"type": "own|third_party|none", "note": "챌린지 이름·원작자"},
    "tool": {"estimator": "sam3d", "body_model": "mhr", "version": "…"},
    "license": {"level": "check", "reasons": ["안무: 남의 안무(○○ 챌린지)", "…"]},
    "quality": {"hands": {"grade": "A|B|C", "over64_left": 0.98, "over64_right": 1.0, "median_box_px": [150, 160], "person_height_px": 899}},
    "created": "2026-…"
  }
  ```
- **Rokoko 약관 확인 결과** (Standard Terms v2.0.1, 2026-07-16 시행, https://www.rokoko.com/studio-term-of-use, 2026-11-13 확인)
  - 출력 권리는 사용자에게 있다: 3.1 "we do not claim ownership over any User Content", 6.3 "You retain all rights to your User Content". 다만 6.2가 "animations"를 서비스 IP로 열거해 충돌하고, 약관이 이를 정리하지 않는다.
  - 출력의 상업·광고 사용과 플랜(무료·유료)별 차이는 약관에 언급이 없다. 그래서 🟢(막는 조항 없음)으로 두고 위 충돌을 사유에 메모한다.
  - 올린 영상과 결과에 Rokoko가 영구·무상 라이선스를 갖고 서비스 개선에 쓸 수 있다(3.4, 6.3). 거부(opt-out) 조항은 없다. 그러므로 **남의 영상은 올리지 않는다**(3.2: 제3자 권리 책임은 사용자).
  - 미확인: 12.1이 가리키는 services-terms-of-use, 개인정보처리방침, 한국어 약관.
- **Studio 화면**: 클립 카드와 갤러리에 🟢/🟡/🔴 배지를 단다. 상세 보기에서 사유, 조문, 링크를 보여 준다.
- **Unity로 넘길 때**: `<이름>.fbx`와 `<이름>.motion.json`을 같은 폴더에 함께 넣는다. Unity에서는 JSON이 FBX 옆에 TextAsset으로 남는다. 영상을 만들 때 이것을 본다.

## 소스 영상 품질 규칙 (2026-11-15)

근거: 5인 안무 영상(720p, 외부 사이트 다운로드본)에서 손가락이 뭉개졌다. SAM 3D Body는 손을 따로 잘라 다시 추정하는데, 원본에서 **손 상자가 64px 이하이면 그 결과를 버리고** 몸 전체에서 대충 잡은 손을 쓴다(`sam3d_body.py`의 hand box size 조건). 측정(`spikes/sam3d/결과.md`):

| 클립 | 사람 키(px) | 손 상자 중간값(px) | 손 상자 64px 초과 프레임 |
|---|---|---|---|
| 손 흔들기(상반신, 720p) | 672 | 약 400 | 100% |
| 걷기·회전(전신, 720p) | 504~552 | 65~81 | 54~82% |
| 5인 안무(전신, 720p) | 357 | 54~55 | 15~23% |
| 같은 안무 공식 4K 원본(24fps) | 1072 | 160~164 | 100% (등급 A) |

4K로 바꾸자 손가락 떨림이 18% 줄고(2.2→1.8도), 편 손가락·편 손바닥 모양이 원본에 가까워졌다(Unity 손 클로즈업 비교). 그러나 빠른 동작에서는 4K 원본도 24fps 모션 블러로 손이 번져서 모델이 손가락을 볼 수 없다. 해상도 다음 한계는 프레임 수와 셔터 속도다.

1. **소스 영상**
   - 추출할 사람의 키가 화면에서 **700px 이상**이어야 한다. 예를 들어 1080p 세로 전신 촬영, 단체 영상이면 4K 원본이다. 700은 위 측정에서 여유를 둔 값이라, 이 규칙으로 찍은 첫 클립에서 다시 확인한다.
   - 30fps 이상(직접 촬영은 60fps)이고, 빠른 손동작이 번지지 않게 셔터를 빠르게(1/250초 이상) 하고 그만큼 밝게 찍는다. 외부 다운로드 사이트처럼 다시 압축한 파일은 쓰지 않는다(위 720p본은 4K 24fps 원본을 720p로 낮춘 것이었다).
   - 고정 카메라, 발까지 나오는 전신, 구간 동안 다른 사람에게 가려지지 않을 것. 카메라가 바뀌는 편집본(예: 무대 영상의 컷 전환)은 한 사람을 끝까지 따라갈 수 없다.
   - 여러 명이 나오면 `infer.py --pick x,y --det-every 8`로 한 명을 고르고, 1초 간격 오버레이로 사람이 바뀌지 않았는지 확인한다.
2. **손 등급** (변환할 때 자동 측정, `.motion.json`의 `quality.hands`에 표기만 하고 막지 않는다)
   - 기준: 두 손 중 낮은 쪽의 "손 상자 64px 초과 프레임 비율". 다른 조건(손목 각도 등)도 있어 실제로 손 정밀 추정이 쓰인 비율은 이보다 같거나 낮다.
   - **A** 90% 이상, **B** 50~90%, **C** 50% 미만.
3. **Unity 카메라 워크** (4단계 「영상 제작 시 확인할 것」 6번)
   - A: 손 클로즈업까지 쓴다.
   - B: 전신·허리 위 샷까지 쓴다. 손 클로즈업은 피한다.
   - C: 전신 원거리 샷, 뒷줄 댄서, 1차 시안에만 쓴다.
   - 손을 꼭 보여야 하는 장면은 Timeline에서 손가락만 덮어쓰는 트랙(손 Avatar Mask)으로 하트·V 같은 손 모양을 직접 넣는다.
4. **처리** (1단계 `cleanup.py`에 넣는다)
   - 팔·손은 몸보다 약하게 평활한다(가우시안 평활이 빠른 손 흔들기를 40%로 줄였다).
   - 손 상자가 64px 이하인 프레임은 손가락을 흔들리는 추정값 대신 직전의 좋은 손 모양으로 유지한다.

## 구조

```
입력 ─┬─ 영상(직접 촬영·AI 영상·남의 영상)  ─┐
      ├─ 이미지 1장(포즈)                    ├─► [추정기 어댑터] ─► 프레임별 파라미터(npz)
      └─ 이미지 여러 장(키프레임)            ─┘     SAM 3D Body (Mac 로컬, 🟢)
                                                     WHAM (forge CUDA, 🟡) — 0-5 결과 보고 결정
                                                     GVHMR/ExMR (forge, 🔴 품질 기준선)
외부 클립 (Rokoko·Mixamo FBX/BVH) ───────────────────────────────┐
                                                                 ▼
        [공통 백엔드] MHR·SMPL → 표준 Humanoid 골격(Mixamo식 뼈 이름) 회전 변환
                      → 평활화(One-Euro) · 발 고정 · 제자리/루트 · 루프
                      → BVH ─► Blender(T7) 헤드리스 ─► Unity Humanoid FBX
                      → 출처 정보 <이름>.motion.json (등급표 기준)
                                                                 │
              ┌──────────────────────────────────────────────────┤
              ▼                                                  ▼
   Studio 3D 뷰어 미리보기(기존 retargetClip)         Unity: 게임 애니메이션 / Timeline + Recorder로 SNS 영상
                                                      (영상 제작 때 출처 정보로 사용 여부 판단)
```

- **표준 형식은 BVH 하나로 한다.** 뼈 이름은 Mixamo식(`Hips, Spine, Spine1, Spine2, Neck, Head, LeftShoulder, LeftArm, LeftForeArm, LeftHand, 손가락…, LeftUpLeg, LeftLeg, LeftFoot, LeftToeBase`)으로 맞춘다. 그러면 다음이 그대로 맞물린다.
  - Unity Humanoid 자동 매핑
  - Studio 뷰어의 `boneKey`/`retargetClip`(studio/web/js/viewer3d.js:1068, :1088)
  - Blender Retarget 확장의 Mixamo 프리셋
  - Rokoko·Mixamo 출력
- **기본 자세는 MHR의 휴식 골격으로 만든다.** MHR은 Apache-2.0이다. 이렇게 하면 🟢 경로에 SMPL이나 HumanML3D 파생 템플릿이 섞이지 않는다. SMPL 입력(WHAM 등)은 변환 모듈의 별도 입력 형식으로 받고, 그 클립은 🟡이 된다.
- **변환은 회전 기반으로 한다.** 관절 월드 회전을 휴식 자세 기준 차이로 표준 골격에 옮긴다. 뷰어의 `retargetClip`과 같은 수식을 numpy로 옮긴 것이다. 위치→IK 방식은 팔뚝 비틀림과 고개 회전을 잃으므로 쓰지 않는다.

## 단계별 계획

표기: 담당 = 에이전트 · 모델 · 경로 · 머신. 검증은 모두 오케스트레이터(Opus)가 직접 실행한다.

### 0단계 — 결정과 검증 (구현 전 관문)

| # | 할 일 | 담당 |
|---|---|---|
| 0-1 | 남은 사용자 결정 (맨 아래 「결정할 것」) | 사용자 |
| 0-2 | 시험 클립 3개 촬영: 걷기(이동), 빠른 회전 댄스, 손동작. 각 5~10초, 고정 카메라, 전신, 본인 출연 | 사용자 |
| 0-3 | **SAM 3D Body Mac 시험**: 별도 환경 생성, 클립 3개에서 프레임별 추정. 측정할 것: 프레임당 초, 최대 메모리, MPS 미지원 연산(CPU로 넘어가는 연산), 손 품질. 결과 npz와 측정 표는 `spikes/sam3d/`에 둔다(커밋 안 함). MPS에서 안 되면 CPU 속도를 잰다 | Claude Code `sonnet` · Orca · Mac |
| 0-4 | **Rokoko Vision 시험**: 무료 월 30초로 같은 클립 → FBX. 이용약관의 상업·광고 조항을 읽고 인용해 등급표에 넣는다 | 사용자(계정) + 오케스트레이터(약관 확인) |
| 0-5 | **WHAM forge 시험 (🟡 후보)**: RTX 2060 6GB에서 같은 클립 처리. 측정할 것: VRAM, 속도, 루트 궤적, 발 미끄러짐. 같은 자리에서 ExMR(🔴)을 품질 기준선으로 돌린다(선택) | Claude Code `sonnet` · Orca · forge |
| 0-6 | 비교 후 영상 경로를 정한다: SAM 3D Body(🟢) / WHAM(🟡) / Rokoko(🟢, 약관 확인 후) 중 주력과 보조 | 오케스트레이터 → 사용자 확인 |

**관문**
- 0-3과 0-5 결과로 2단계에 넣을 추정기를 정한다.
- 둘 다 쓸 만하지 않으면 2단계 추정기를 빼고 1·3·4단계만 진행한다. 남는 것은 외부 클립, 이미지 키프레임, Unity 넘기기다.

**진행 상황 (2026-11-14)**
- **MoMask 시험 완료** (`spikes/momask/결과.md`)
  - 맥 MPS에서 돈다(`envs/momask`, Python 3.11, torch 2.15). 생성은 샘플당 0.15초, 프롬프트당 약 20초.
  - 품질: 걷기·손 흔들기는 쓸 만하다. 칼 휘두르기는 동작이 작다. 춤·회전은 떨림과 발 미끄러짐이 커서 정리가 필수다.
  - Unity 6000.3.27f2(맥 T7)에서 Humanoid 임포트 통과: Avatar 유효, 뼈 22개 매핑. 손가락은 없다.
- **`bvh_to_fbx.py` 버그 수정**: BVH 임포터가 장면 길이를 줄이지 않아 모든 FBX가 250프레임(12.45초)으로 구워지던 문제다. 액션 길이에 맞추도록 고쳤고, Unity 클립 길이가 BVH와 일치하는 것을 확인했다. 기존 `motion-pipeline/output/*.fbx`도 같은 문제가 있었을 수 있다. 클립 이름이 `Scene`으로 나오던 문제는 2026-11-14에 고쳤다(테이크 이름 = 파일 이름).
- **SAM 3D Body 시험** (`spikes/sam3d/결과.md`, 2026-11-14 영상까지)
  - 이미지: 맥 MPS에서 장당 6~13초, 최대 메모리 약 18GB. 자세와 손가락이 맞다.
  - 영상: Mixkit 무료 클립 3개(걷기, 발레 회전, 손 흔들기)로 시험했고 시험 뒤 원본은 지웠다. 첫 프레임에서만 사람을 찾고 이후에는 이전 프레임 관절 범위에 탐지기 여백 비율을 씌워 상자를 만들며, 화각도 첫 프레임 값을 재사용하면 **프레임당 2.3초**다(매 프레임 탐지는 메모리 부족으로 27초).
  - 정확도: 세 클립 모두 자세가 맞고, 회전 중 앞뒤 뒤집힘이 없다. 단 가려진 손(가방끈 잡은 손)은 일부 프레임에서 엉덩이 쪽으로 튄다. 상자를 고정 여백으로 크게 잡으면 더 자주 튄다.
  - 흔들림(0.3초 창 평활과의 차이): 몸 관절 7~20mm, 손가락 끝 21~30mm. **시간 평활과 튀는 프레임 제거가 필수**다(1단계 `cleanup.py`).
  - 변환: `spikes/sam3d/to_bvh.py`가 MHR 관절 회전을 기본 자세 대비 회전으로 바꿔 Mixamo 이름 52개 뼈(손가락 포함) T자세 BVH로 쓴다. 블렌더에서 다시 읽어 뼈 방향이 SAM 출력과 0~1도 안에서 맞는 것을 확인했다. 1단계 `retarget.py`의 기준 구현으로 쓴다.
  - Unity 적용 시험(forge, 게임 프로젝트의 MMD 영상용 브랜치 캐릭터, Claude Code `fable` · Orca):
    - 1차: 아바타는 유효했지만 동작이 틀렸다. Unity가 메시 없는 FBX의 기본 자세를 첫 애니메이션 프레임에서 읽기 때문이다.
    - 고침: 공통 T자세 기준 FBX와 "Copy From Other Avatar", 고정 뼈대, 바닥 맞춤, 튀는 프레임 제거, 클립 이름.
    - 2차: **시험 캐릭터에서 동작이 맞다**(팔·다리 2~7도, 손가락 3~13도, 발 평균 1~3cm). 남은 것: 수평 이동 제거(`--in-place`, Unity 설정으로는 안 됨), 빠른 손동작을 지우지 않는 평활, 걷기 발 뜸, 추정기의 앞숙임·무릎 굽힘 편향. 1단계 `cleanup.py` 설계에 넣는다.
- **`bvh_to_fbx.py` 기본 자세 수정 (2026-11-14)**: 메시 없는 뼈대 FBX에는 BindPose가 없다. 애니메이션 앞 프레임에 T자세 키를 넣고 그 프레임에서 내보내도록 고쳐서 Blender는 T자세를 읽는다. **Unity는 이것과 상관없이 첫 애니메이션 프레임을 기본 자세로 읽는다**(1차 Unity 시험에서 확인). 그래서 Unity에서는 T자세 기준 FBX로 아바타를 만들고 클립은 "Copy From Other Avatar"를 쓴다(1단계 설계에 반영할 것). 테이크 이름도 파일 이름으로 바꿨다(이전에는 모두 `Scene`). MoMask FBX 12개도 다시 만들었다.
- **Rokoko**: 약관 확인 완료(위 「출처 표기」). 사용자가 직접 시험할 차례다.

### 1단계 — 공통 모션 백엔드 (모든 경로가 공유)

**구현 결과 (2026-11-15, 브랜치 `feat/motion`, 오케스트레이터가 0단계 시험 코드를 옮김).** 아래 원래 계획과 다른 점만 적는다.
- 실행: `scripts/motion.sh run <영상> <이름> --source … --choreo … [--start 초 --duration 초 --pick x,y --smooth light|strong|off --in-place]`, 보정만 바꿀 때 `scripts/motion.sh export <이름> --smooth strong`(추정 없이 3초). 결과는 `output/motion/<이름>/`(`src.mp4`, `guide_audio.wav`, `frames/`, `source.json`, `<이름>_<보정>.bvh/.fbx/.motion.json`)와 `output/motion/reference_tpose.fbx`.
- **카메라 초점 거리 (2026-12-17, MoGe-2 제거)**: MoGe-2 가중치가 2026-12-11에 CC BY-NC-SA 4.0(비상업)으로 바뀌고 원래 HF 저장소에서 지워졌다(그 뒤로 온라인 `run`이 404로 멈췄다). 그래서 화각을 추정하지 않고 초점 거리(픽셀)를 넣는다. 순서: `run --focal-px F` → 원본 영상 옆이나 한 단계 위 폴더의 `takes.csv`에서 `name`(또는 `original`)이 영상 이름과 같은 행의 `focal_px` → SAM 3D Body 기본값(화면 대각선 픽셀). 쓴 값과 출처는 `source.json`과 `.motion.json`의 `camera {focal_px, source}`에 남는다. 폰·해상도·모드(광각/망원, 손떨림 보정 등)마다 한 번 체커보드 영상을 찍어 `envs/sam3d/bin/python -s -m motion.camera 영상.mov --board 9x6`으로 잰다(OpenCV calibrateCamera, 안쪽 교차점 수, 판을 여러 각도로 기울여 찍는다). 출력의 `focal_px`를 `takes.csv`에 적는다. 이제 MoGe를 받거나 읽는 코드가 없어 `HF_HUB_OFFLINE` 없이 온라인으로 돈다. `models/motion/hf-cache`에 받아 둔 MoGe 가중치는 지우지 않았다(쓰지 않음).
- **내보내기 이름과 규칙 (2026-12-17)**: `<이름>_<보정>[_inplace][_footlock].bvh/.fbx/.motion.json`. 루트 모션판은 예전 이름 그대로이고, `--in-place`판과 `--foot-lock`판은 이름이 달라 서로 덮어쓰지 않는다. `run`·`export`의 `--both`는 루트판과 제자리판을 함께 내보낸다. 게임 클립 규칙: 걷기·대기는 제자리(`_inplace`), 공격 스텝은 루트 모션(이름에 접미사 없음). 어느 쪽을 쓸지는 프로그래머가 고르도록 `--both`로 둘 다 넘긴다.
- **발 고정 `--foot-lock` (기본 꺼짐, 2026-12-17)**: 디딘 발의 미끄러짐을 줄인다. 디딤 = 체중을 받는 점(뒤꿈치, 뒤꿈치가 발볼보다 1.5 cm 넘게 뜨면 발볼)이 바닥에서 3 cm 안이고 0.4 m/s 미만으로 약 0.13초 넘게 머무는 구간(약 0.13초 미만의 높이 잡음은 디딤을 끊지 않음). 그 점을 디딤 동안 한 자리에 두고(디딤 도중 뒤꿈치 → 발볼로 넘어가면 넘어가는 순간의 자리를 이어받음), 발은 회전을 그대로 둔 채 통째로 옮긴다. 옮기는 거리는 최대 5 cm로, 그보다 멀리 벗어난 발(추정 흔들림이나 끌기)은 넘는 만큼 천천히 미끄러진다. 보정은 약 0.13초(큰 보정은 0.3 m/s 이하가 되게 더 길게)에 걸쳐 들어오고 빠지며, 다음 디딤과 겹치면 바로 이어진다. 목표가 다리 길이 밖이면 엉덩이를 필요한 만큼만(부드럽게) 내리고, 그 구간은 두 다리 모두 IK로 풀어 들린 발이 같이 가라앉지 않게 한다. 무릎은 허벅지 앞(+Z) 쪽으로 굽는 2-본 IK(UpLeg·Leg만 돌림)이다. 실제 클립에서 허벅지 +Z와 무릎이 굽는 방향의 차이는 중앙값 2°, 최대 7.5°다. 다른 뼈는 바뀌지 않는다. 실제 클립 6개(춤 4, 오너 fist 루트판·제자리판, 2026-12-17): 디딤 중 발 속도 평균 0.09–0.20 → 0.02–0.12 m/s, 다리 프레임 간 최대 회전은 춤 4개에서 그대로(+0.4° 이하), 오너 fist 루트판 2.1 → 3.9°(여러 프레임에 고르게 퍼짐), 엉덩이 최대 2.5 cm 내림, 다리 길이로 자른 프레임 0. 제자리판에서는 몸이 움직이지 않으니 발이 몸 이동만큼 미끄러지는 것이 정상이고, 그런 발(0.4 m/s 이상)은 디딤으로 잡지 않는다. `.motion.json`의 `cleanup.foot_lock`에 기록한다.
- `run`·`export`의 `--no-collapse-filter`는 기본 활성인 무너진 프레임 대체를 끈다 (원본 `frames/*.npz`는 바꾸지 않음). 대체 기준: 카메라 거리가 비유한·0 이하, 사람 상자 넓이 0, 또는 약 1초 중앙값의 1.5배 초과·1/1.5 미만(정상 클립 9개는 최대 1.19배, 오너 punch의 무너짐 시작 프레임은 1.9배라 2배 기준에서 놓쳤다, 2026-12-17).
- 파일: `motion/estimate.py`(SAM 3D Body, `--pick`·IoU 추적), `motion/bvh.py`(리타겟·평활 프리셋·바닥·BVH 쓰기), `motion/provenance.py`(등급·손 등급), `motion/cli.py`, `scripts/motion.sh`, `scripts/blender/bvh_to_fbx.py`, `config/motion_licenses.json`, `motion/requirements.lock`·`motion/sam3d-apple-silicon.patch`(환경 재현용), `tests/motion/test_motion.py`.
- 평활 프리셋: `light`(5프레임 중앙값 + 가우시안 0.75프레임, 기본) / `strong`(1.5프레임) / `off`. 손가락은 2배. One-Euro 대신 0단계에서 검증한 방식을 썼다.
- 환경은 `envs/motion`을 새로 만들지 않고 0단계의 `envs/sam3d`를 쓴다. 모델 소스(sam-3d-body, MHR, MoGe, dinov3)는 `envs/src/`로 옮겼다(MoGe·MHR은 이 경로를 가리키는 편집 설치). MoGe는 2026-12-17부터 쓰지 않는다(아래 「카메라 초점 거리」).
- 하지 않은 것: 모듈 분할(skeleton/retarget/cleanup은 `bvh.py` 하나), SMPL-24 입력, 발 고정(2-본 IK, 2026-12-17 `--foot-lock`으로 추가), 루프 블렌딩, 프레임레이트 변환, `setup_motion_env.sh`(잠금 파일·패치만 저장소에 둠, 새 설치는 시험 안 함), 손 상자 64px 이하 프레임의 손가락 유지(「소스 영상 품질 규칙」 4번).
- 확인: pytest 7개 통과(BVH 왕복 오차 1e-4 이하, 프리셋 순서, 1프레임 튐 제거, 빠진 프레임 반복, 휴식 자세 변환, 등급, 손 등급). 4K 안무 프레임에서 시험 코드와 BVH가 0.0까지 같다. 3초 구간 `run` 전체 4분 26초. forge Unity 6000.3: 기준 아바타 `isValid && isHuman`, 클립 2개 아바타 유효, 길이 29.988초·23.976fps가 `.motion.json`과 일치, 재생 시 몸 방향이 원본과 맞음.

- **새 파일** (모두 별도 환경에서 실행)
  - `motion/skeleton.py`: 표준 Humanoid 골격(이름, 부모, MHR 휴식 오프셋)
  - `motion/bvh.py`: BVH 쓰기·읽기
  - `motion/retarget.py`: 입력은 MHR와 SMPL-24 두 가지. 관절 회전 → 표준 골격 로컬 회전과 루트 이동
  - `motion/cleanup.py`: 쿼터니언 One-Euro 평활화, 발 접지 감지(속도·높이 임계값)와 발 고정(2-본 IK), 제자리 처리, 루프(시작·끝 블렌딩), 프레임레이트 변환
  - `motion/provenance.py`: 등급표 읽기, 세 축 중 가장 나쁜 등급 계산, `.motion.json` 쓰기
  - `motion/cli.py`: `python -m motion.cli {estimate,clean,export}`
  - `config/motion_licenses.json`: 초기 등급표. 자료조사 문서의 조문·링크로 채운다
  - `scripts/blender/bvh_to_fbx.py`: `ComfyUI/motion-pipeline/bvh_to_fbx.py`를 옮긴 것. 경로는 인자로 받는다
  - `scripts/env.sh`: 이미 있음(2026-11-13). 도구·캐시 경로를 T7 `envs/`로 고정한다
  - `scripts/setup_motion_env.sh`: `env.sh`를 읽은 뒤 `envs/motion/` 생성(T7의 uv와 Python, 잠금 파일로 재현). 넣을 것: torch, sam-3d-body, pymomentum/MHR, imageio-ffmpeg(영상 프레임 풀기용 ffmpeg 바이너리 포함)
  - `tests/motion/test_bvh_roundtrip.py`, `test_retarget.py`, `test_cleanup.py`, `test_provenance.py`
- **수정 파일**
  - `.gitignore`: `/envs/`, `/spikes/` 추가
  - ~~`vnlib/config.py`: 설정 기본값에 `blender_path` 추가.~~ (2026-11-15 되돌림: 변환은 `scripts/blender.sh`를 쓰고 이 설정을 읽는 코드가 없다) 기본 `/Volumes/T7/Applications/Blender.app/Contents/MacOS/Blender`. 키 추가만 하고 기존 동작은 바꾸지 않는다. `vnlib`은 「수정 금지」 규칙이 있는 모듈이므로 이 한 줄은 사용자 확인 후에 넣는다. 확인을 못 받으면 `studio/motion.py` 안의 상수로 둔다.
- **담당**: Copilot `gpt-6.1-terra` · Orca · Mac, `feat/motion` 워크트리. 수식과 테스트를 명세할 수 있는 작업이다. 교차 리뷰는 Antigravity `gemini-4-argon-high`.
- **완료 기준 (오케스트레이터가 직접 실행)**
  - pytest 통과
    - 알려진 회전 → BVH → 다시 읽어 오차 1e-4 이하
    - 평활화 후 발 접지 구간에서 발 위치 변화 1cm 이하
    - 등급은 세 축 중 가장 나쁜 쪽
  - 0-3의 npz → BVH → FBX와 `.motion.json` 생성(T7 Blender)
  - **forge Unity 6000.3에서 FBX를 Humanoid로 임포트**: Avatar `isValid && isHuman`, 클립 길이 일치. Unity CLI로 확인한다

### 2단계 — 영상·이미지 → 모션 (Studio 통합)

- **2-1 추정기 어댑터**
  - `motion/estimate_sam3d.py`(Mac)
    - 영상을 프레임으로 풀고(imageio-ffmpeg), 사람을 고른다(가장 큰 1명 또는 사용자가 지정한 상자, 프레임 간 IoU 추적).
    - 배치 추정 결과를 npz로 저장한다.
    - 시작 전에 ComfyUI `/free`로 모델을 내린다. 통합 메모리 24GB를 SDXL과 같이 쓰기 때문이다.
  - `motion/estimate_wham.py`(forge): 0-5에서 채택한 경우에만 만든다. forge에서 CLI로 돌리고, 결과 npz를 Studio의 「추정 결과 가져오기」로 넣는다. Mac에서 forge를 원격 실행하는 자동화는 나중에 한다.
  - **영상 전처리**(챌린지·남의 영상 대비)
    - 컷 감지와 구간 자르기
    - 좌우 반전 켜고 끄기(셀카 반전 영상)
    - 여러 명 중 대상 인물 고르기
    - 원본 오디오를 박자 가이드로 따로 저장(`guide_audio.m4a`). Unity에서 Timeline 타이밍을 맞추는 데만 쓴다
  - 담당: Claude Code `sonnet` · Orca · Mac(SAM) / forge(WHAM). 모델을 직접 돌려야 한다.
- **2-2 Studio**
  - 새 파일
    - `studio/motion.py`: API와 실행기. 하위 프로세스는 `scripts/env.sh`와 같은 환경 변수로 띄운다(도구·캐시가 Mac에 새지 않게). 한 번에 1개를 하위 프로세스로 돌리고, 진행률·취소를 지원하며, ComfyUI 작업 중에는 대기한다. `jobs.py`는 건드리지 않는다. 기존 작업 큐의 회귀 위험을 피하기 위해서다.
    - `studio/web/js/views/motion.js`: 「모션」 탭
      - 영상·이미지·폴더 올리기, 위 전처리 옵션, fps
      - 정리 옵션: 평활화 강도, 발 고정, 제자리/루트 이동, 루프
      - **출처 입력(필수)**: 원본(직접 촬영 / 직접 만든 AI 영상(생성기) / 남의 영상 / 모름)과 안무(자체 / 남의 안무: 챌린지 이름·원작자 / 해당 없음)
      - 원본 영상과 3D 미리보기를 나란히 놓고 같은 시간축으로 맞춘다
      - 등급 배지와 근거 보기
      - 「Unity로 내보내기」: FBX + `.motion.json`(+ 가이드 오디오)을 한 폴더로 묶는다
    - `studio/web/help/motion.html`: 사용법, 촬영 팁, 등급의 뜻, Unity 임포트 설정
  - 수정 파일
    - `studio/server.py`: 라우트 등록
    - `studio/web/index.html`과 라우터: 탭 추가
    - `studio/web/js/viewer3d.js`: BVHLoader로 결과를 불러 기존 `retargetClip`에 넘긴다. VRM 대상의 뼈 이름 매핑을 확인한다
    - `vn.py`: `motion` 명령(출처는 `--source`, `--choreo` 옵션으로 받는다)
    - `README.md`: 모션 절. 「3D 모션 파이프라인 (통합 예정)」 절에 HY-Motion 한국 제외(🔴)와 MoMask(🟡)를 적는다
  - 결과물: `output/motion/<이름>/{<이름>.bvh, <이름>.fbx, <이름>.motion.json, src.mp4, guide_audio.m4a}`
  - 담당: Claude Code `sonnet` · Orca · Mac. 여러 파일을 고치고, 한국어 UI 문구와 기존 관례를 따라야 하는 작업이다. 리뷰는 Antigravity `gemini-4-argon-high`.
- **2-3 이미지 → 포즈·키프레임**
  - 이미지 1장 → 1프레임 클립(포즈 에셋 FBX)
  - 같은 3D 관절을 투영해 기존 포즈 라이브러리(`input/poses/`, `vnlib.pose.draw`)에도 저장한다. 3D로 잡은 자세를 ControlNet에 바로 쓸 수 있다.
  - 이미지 여러 장 → 키프레임 보간 클립(slerp와 이징, 사용자가 시간 지정)
  - 담당: 2-2 작업자 후속 작업
- **완료 기준**
  - 0-2 클립 3개를 Studio에서 처리해 FBX가 나오고, 뷰어에서 Mixamo 리그와 VRM 캐릭터에서 재생되며, Unity Humanoid 임포트가 통과한다.
  - 원본·안무 출처가 `.motion.json`과 배지에 표기된다(남의 안무 → 🟡).

### 3단계 — 외부 클립 가져오기 (Rokoko·Mixamo·라이브러리·MoMask)

- 「모션」 탭에 FBX·BVH 올리기를 추가한다. Blender 헤드리스로 표준 골격 BVH로 바꾸고(이름 매핑 테이블), 출처를 입력받아 등급을 표기한 뒤, 같은 라이브러리·미리보기·내보내기 경로로 보낸다.
- MoMask(🟡)를 쓰기로 하면(결정 3), 기존 `motion-pipeline`의 BVH도 이 경로로 들어온다. 환경 경로 정리가 먼저 필요하다(README 참조).
- 새 파일: `scripts/blender/import_to_bvh.py`
- 수정 파일: `studio/motion.py`, `views/motion.js`
- 담당: Copilot `gpt-6.1-terra` · Orca · Mac
- **상태 (2026-12-17, 브랜치 `JJH0204/vn-studio-phase-2`)**: 구현함. `scripts/motion.sh import|text`, Studio 「파일 가져오기」·「글로 만들기(🟡 시안용, 판매용 모드에서 숨김·거부)」. 결과는 `이름_off.{bvh,fbx,motion.json}`(추정 프레임 없음). 이름표: Mixamo 접두사, MoMask(`LeftToe`), Unreal 마네킹. Z-up 뼈대는 Y-up으로 돌리고 cm는 m로. 시험: `tests/motion/test_motion_import.py`(표준 골격 → Mixamo식 FBX → 가져오기, 관절 위치 1 mm 이내). **Unity 임포트는 미확인.**

### 4단계 — Unity로 넘기기와 영상 제작

- **VN-Pipeline이 넘기는 것**: 「Unity로 내보내기」 폴더 하나.
  - `<이름>.fbx`
  - `<이름>.motion.json`
  - `guide_audio.m4a`(있으면)
  - `README.txt`: 임포트 설정 한 장
- **Unity 임포트 설정** (help에도 적는다)
  - Rig: Humanoid. 기준 T자세 FBX(`to_bvh.py tpose`)만 Create From This Model(Spine2 → UpperChest 지정), 클립은 Copy From Other Avatar로 그 아바타를 쓴다(메시 없는 FBX는 Unity가 첫 애니메이션 프레임을 기본 자세로 읽는다)
  - Animation: Loop Time(루프 클립). Root Transform Rotation·Position(Y)·(XZ)의 Based Upon은 **Original**로 둔다. 기본값(Body Orientation)은 첫 프레임 몸 방향을 정면으로 삼아, 옆을 보며 시작하는 춤이 통째로 돌아간다(2026-11-15 확인). 수평 이동은 Bake Into Pose로 없어지지 않으니 제자리 클립은 변환기 `--in-place`로 만든다
  - Timeline: 영상 카메라 기준 방향을 살리려면 Animation 클립의 Remove Start Offset을 끈다
  - JSON은 FBX 옆에 그대로 둔다
- **영상 제작 (Unity 쪽, 별도 계획)**
  - 9:16 카메라, 툰 셰이더 캐릭터, Timeline에 애니메이션 + 가이드 오디오 배치, Recorder로 1080×1920 출력.
  - 같은 FBX를 게임과 영상에 같이 쓴다.
  - 어느 Unity 프로젝트에서 만들지(게임 프로젝트 / 홍보 전용 프로젝트, forge / Mac T7)는 영상 제작을 시작할 때 정한다.
- **영상 제작 시 확인할 것** (출처 판단은 여기서 한다)
  1. **도구 등급**: `.motion.json`의 `license.level`과 사유. 🟡·🔴이면 이번 영상에 쓸지 정한다.
  2. **원본**: 남의 영상에서 뽑은 클립이면, 직접 촬영본으로 다시 만들지 정한다.
  3. **안무**: 챌린지·남의 안무면 공식 챌린지인지, 원작자·소속사에 문의할지 정한다. 기업 홍보는 개인 참여와 다르게 볼 수 있다.
  4. **음원**: 영상은 음원 없이 렌더한다. 업로드할 때 그 계정이 쓸 수 있는 사운드를 붙인다(TikTok 비즈니스 계정은 CML만). 챌린지 곡을 영상 파일에 직접 넣으려면 별도 음원 라이선스가 필요하다.
  5. **캐릭터 비율**: 애니풍 캐릭터는 실제 사람 동작을 그대로 얹으면 손이 머리나 몸을 뚫고 지나가는 일이 생긴다. Unity 미리보기에서 확인하고, 필요하면 Blender에서 고친다. 반대로 머리가 크고 팔이 짧으면 머리 위 X자 팔처럼 손이 닿아야 할 곳에 못 닿는다(시험 캐릭터, 2026-11-15).
  6. **손 등급**: `.motion.json`의 `quality.hands.grade`(A/B/C)에 맞춰 카메라 거리를 정한다(「소스 영상 품질 규칙」 3번).

### 5단계 — 나중에 (지금 하지 않음)

- GVHMR/ExMR급 시간 축 모델을 출시용으로 쓰려면 상업 라이선스를 확보해야 한다. ZJU와 SMPL 상업 라이선스 둘 다 필요하다.
- 키프레임 조건부 생성(보간 모델): 이번 조사에서 다루지 못했다.
- 표정(MHR 표정 파라미터 → VRM BlendShape).
- Mac Studio에서 forge 추정기를 원격으로 자동 실행.
- Unity에서 `.motion.json`을 읽어 인스펙터에 등급을 보여 주는 에디터 스크립트.

## 테스트 영향

- **현재 자동 테스트가 없다.** 이번에 `tests/motion/`(pytest, `envs/motion`에서 실행)을 새로 만든다. 대상은 BVH 왕복, 회전 변환, 평활화·발 고정의 수치 기준, 등급 계산이다.
- **E2E 스모크**: `scripts/test_motion_e2e.sh`. 짧은 시험 영상 → BVH → FBX(T7 Blender) + `.motion.json`이 나오는지 확인한다.
- **Unity 검증**: forge에서 Unity CLI로 FBX를 임포트하고 Humanoid Avatar가 유효한지 확인한다. 오케스트레이터가 직접 한다.
- **기존 기능 회귀**
  - `jobs.py`는 수정하지 않는다. `vnlib/`는 `config.py` 설정 키 하나만 추가할 수 있다(사용자 확인 후). 생성 작업 큐에는 영향이 없다.
  - 영향받는 곳은 `server.py` 라우트와 `viewer3d.js`다. 수동으로 다시 확인할 것:
    - 프롬프트 추출 탭에서 VRM과 Mixamo FBX 재타겟 미리보기, 3D → 포즈 저장
    - 빠른 미리보기 생성 1건
    - 원격 접속(휴대폰)에서 탭 열림
  - 동시 실행: 모션 추정 중 생성 요청이 대기하는지, 생성 중 모션 요청이 대기하는지 확인한다.

## 롤백

- 모든 코드는 VN-Pipeline git `feat/motion` 브랜치에서 단계별 커밋으로 만든다. 단계 단위로 `git revert`할 수 있고, main 병합 전에는 브랜치를 버리면 끝이다.
- 별도 환경 `envs/motion/`과 모델 `models/motion/`은 폴더째 지우면 원상태다. 엔진 Python, ComfyUI, T7의 Blender.app은 건드리지 않는다.
- Studio의 「모션」 탭은 라우트·탭 등록 두 곳만 되돌리면 사라진다. 결과물은 `output/motion/`에만 쌓인다.
- 0단계 시험물(`spikes/`)은 git에 넣지 않는다.

## 위험

- **SAM 3D Body가 MPS에서 안 돌거나 너무 느릴 수 있다.** 0-3에서 확인한다. 대안은 CPU, WHAM(forge, 🟡), Rokoko(🟢).
- **WHAM이 RTX 2060 6GB에 안 들어갈 수 있다.** 0-5에서 확인한다.
- **프레임별 추정의 흔들림과 루트 부재.** 평활화와 발 고정으로 줄이지만, 빠른 댄스는 품질이 모자랄 수 있다. 홍보용 댄스는 WHAM이나 Rokoko 쪽이 현실적일 수 있다.
- **SAM License 8조**: Meta가 약관을 고치면 즉시 적용된다. 학습 데이터 라이선스도 미확인이다. 사용한 모델 버전과 약관 사본을 `models/motion/LICENSES/`에 보관하고, 등급표의 `checked` 날짜를 갱신한다.
- **SMPL 파일 다운로드**(🟡 경로) 자체가 비상업 약관 동의를 요구한다. 그래서 등급표의 사유에 이 사실을 그대로 적는다.
- **HF 접근 승인**이 필요하다. 사용자 계정으로 신청해야 한다.
- **통합 메모리 경합**(ComfyUI와 동시 실행). 실행기를 서로 배타적으로 돌려서 막는다.
- **출처 정보가 Unity에서 떨어져 나갈 수 있다.** JSON을 FBX와 같은 폴더·같은 이름으로 묶어 넘겨서 줄인다. 영상 제작 체크리스트 1번에서 다시 본다.

## 결정할 것 (사용자)

1. ~~출시·홍보물 라이선스 기준~~ → 회색지대 허용. 출처는 표기만 하고, 사용 판단은 영상 제작 때 한다 (2026-11-13 확정)
2. **유료 서비스**: 무료 30초 시험 뒤 Rokoko Vision Basic(월 $10~12, 600초)을 구독할지.
3. **기존 텍스트→모션**: MoMask(🟡)를 3단계 가져오기 경로로 쓸지. HY-Motion은 한국 제외라 🔴로 고정한다. → 결정(2026-12-17): MoMask는 시안용으로만 Studio에 넣고(판매용 모드에서 숨김·거부), HY-Motion은 가중치(HY-Motion 1.0 Lite 1.7G, Qwen3-8B fp8 인코더 8.8G)·ComfyUI-HyMotion 노드·`ComfyUI/miniconda3`(3.7G)와 함께 삭제했다.
4. ~~Blender~~ → T7 `/Volumes/T7/Applications/Blender.app` 5.1.2 사용 (2026-11-13 확정·동작 확인). 5.2.4 LTS 추가 설치는 선택.
5. ~~SAM 3D Body HF 접근 신청~~ → 승인됨, 가중치는 T7 `models/motion/` (2026-11-13)
6. ~~`vnlib/config.py`에 `blender_path` 설정 키 추가~~ → 허용, 추가함 (2026-11-13) → 쓰는 코드가 없어 사용자 요청으로 되돌림 (2026-11-15)
7. ~~SNS 영상 제작 위치~~ → Unity에서 제작 (2026-11-13 확정). 어느 Unity 프로젝트·머신에서 할지는 영상 제작 시작 때 정한다.
