# KOAD: Korea–OpenAlex Author Disambiguation

한국 대학 교수 명부·학위·재직 이력과 OpenAlex 논문을 결합해 동명이인 논문을 판별하는 재현 가능한 Python 라이브러리입니다. 1차 단계는 비용 없이 결정적으로 실행되며, 애매한 사례만 선택적으로 Claude Code, Gemini CLI, Antigravity CLI에 보낼 수 있습니다.

## 핵심 원칙

- 박사 취득 전 5년부터 박사 취득년까지를 박사 논문 탐색 구간으로 사용합니다.
- 첫 seed는 **박사기관뿐 아니라 학과/전공까지 맞아야** 합니다. 같은 KAIST라도 물리학과와 기계공학과는 동일 근거가 아닙니다.
- seed 논문군과의 핵심 공저자, 당시 기관, 주제 거리, 논문 그래프 경로를 함께 봅니다.
- ORCID는 보조 증거입니다. OpenAlex 저자 프로필 자체가 합쳐졌을 수 있으므로 ORCID만 일치하는 논문은 자동 보존하지 않습니다.
- 네트워크과학↔이산수학, 생태동역학 모델링↔수리생물학처럼 연결 증거가 있는 학제 연구는 보존합니다.
- 연구년·겸임·복수 소속은 논문 동일성 연결이 있으면 정상 이력으로 보존합니다.
- 원본 DB를 직접 삭제하지 않습니다. 최종 판단은 감사 가능한 overlay DB로 만듭니다.

자세한 판정식은 [docs/METHODOLOGY.md](docs/METHODOLOGY.md), 입출력 구조는 [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md)를 참고하세요.
공개 릴리스 단계에서 KOAD 판정 뒤에 적용하는 규칙(경력 일관성 동명이인 제거, 추가 author ID의 기관×시기 회수, 사람의 명시적 결정)은 [docs/RELEASE_RULES.md](docs/RELEASE_RULES.md)와 `src/koad/release_rules.py`에 있습니다.

## 설치

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

외부 Python 패키지는 필요하지 않습니다. Python 3.11 이상과 SQLite가 있으면 됩니다.

## 1차 자동 판별

전체 교수:

```bash
koad classify \
  --db /path/to/professor_affiliation_timeline_through_2026.sqlite \
  --output outputs/run-2026
```

특정 OpenAlex 저자 ID, 내부 교수 ID 또는 논문 근거가 있는 100명 표본:

```bash
koad classify --db /path/to/input.sqlite --output outputs/by-openalex-id \
  --openalex-id A1234567890

# URL 형식도 허용합니다: https://openalex.org/A1234567890
koad classify --db /path/to/input.sqlite --output outputs/one \
  --professor-uid prof:physics:example001

koad classify --db /path/to/input.sqlite --output outputs/sample \
  --limit 100 --with-works-only
```

`--openalex-id`는 `A…` ID와 OpenAlex URL을 정규화합니다. 명부의 한 셀에 복수 ID가 쉼표·세미콜론 등으로 표기된 경우에도 해당 ID를 찾아 같은 교수 레코드의 연속성 증거를 판정합니다.

결과는 `true_papers.jsonl`, `namesake_papers.jsonl`, `review_queue.jsonl`, `professor_identity_summary.jsonl`, `identity_decisions.sqlite`로 나뉩니다. 설정과 입력 DB SHA-256은 `run_manifest.json`에 기록됩니다.

### 학과 계보 연동 (국내 대학)

[korea-university-department-evolution](https://github.com/Gahyoun/korea-university-department-evolution)의 대학알리미 학과 계보(2014–2026)를 쓰면, 학과가 그때 무슨 이름이었는지를 근거로 교내 동명이인을 제외하고 개명된 본인 학과의 논문을 보존합니다.

```bash
git clone --depth 1 https://github.com/Gahyoun/korea-university-department-evolution ../dept
koad classify --db /path/to/input.sqlite --output outputs/run-2026 --department-history ../dept
```

규칙은 [docs/METHODOLOGY.md §4.1](docs/METHODOLOGY.md)을 참고하세요.

## 2차 선택 판별

설치/로그인 상태 확인:

```bash
koad providers
```

먼저 전달될 익명 payload와 실행 명령만 확인할 수 있습니다.

```bash
koad adjudicate \
  --decision-db outputs/run-2026/identity_decisions.sqlite \
  --provider claude \
  --output outputs/run-2026/claude.jsonl \
  --limit 10 --dry-run
```

실제 판정에서는 `--dry-run`을 제거합니다. `--provider`는 `claude`, `gemini`, `antigravity` 중 하나입니다. 이름·ORCID·OpenAlex work ID·교수 토큰은 외부 CLI에 보내지 않고, 논문 메타데이터와 판정 증거만 전달합니다. 교수 토큰을 역산할 수 없게 하려면 1차 판정 전에 비밀 키를 설정합니다: `export KOAD_TOKEN_KEY=…`(키는 저장소에 두지 않습니다).

CLI 옵션은 각 공식 문서를 기준으로 구현했습니다: [Claude Code CLI](https://code.claude.com/docs/en/cli-usage), [Gemini CLI headless mode](https://github.com/google-gemini/gemini-cli/blob/main/docs/cli/headless.md), [Antigravity headless mode](https://antigravity.google/docs/cli/headless/).

## 최종 overlay

```bash
koad build-overlay \
  --decision-db outputs/run-2026/identity_decisions.sqlite \
  --adjudication outputs/run-2026/claude.jsonl \
  --adjudication outputs/run-2026/antigravity.jsonl \
  --output outputs/run-2026/final_identity_overlay.sqlite
```

1차 `high` 자동 판정은 그대로 적용합니다. 1차 review는 단일 CLI의 `high` 판정 또는 복수 CLI의 다수결이 있을 때만 해소합니다. CLI끼리 충돌하면 review로 남습니다.

## 웹용 DB 복사본 생성

원본을 덮어쓰지 않고 웹 빌드용 복사본에 판정을 적용합니다.

```bash
koad apply-copy \
  --source-db /path/to/private.sqlite \
  --decision-db outputs/run-2026/identity_decisions.sqlite \
  --output-db outputs/run-2026/private_web.sqlite
```

`keep`과 `drop`만 반영하고 `review`는 원래 DB 판단을 유지합니다. 바뀐 행은 `koad_application_audit`에 이전·이후 판단과 판정 이유를 저장합니다. `affiliation_periods`에서도 제외 논문 ID를 제거하므로 잘못 집계된 논문 소속이 웹 경력으로 다시 나타나지 않습니다.

## 테스트

```bash
python -m unittest discover -s tests -v
```

## 공개 저장소 주의사항

`outputs/`는 `.gitignore`에 포함되어 있습니다. 실명, ORCID, 원본 DB, API 키, 판정 산출물은 커밋하지 마세요. 라이브러리 코드와 합성 테스트만 공개 저장소에 올리는 구성을 권장합니다.
