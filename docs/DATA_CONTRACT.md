# 데이터 계약

## 입력 SQLite

현재 adapter는 다음 테이블을 읽습니다.

- `professors`: `professor_uid`, `name`, `subject`, `openalex_id`, `phd_year`
- `education`: `professor_uid`, `degree_level`, `institution_unit_id`, `confidence`, `education_id`
- `career_positions_v2`: `professor_uid`, `institution_unit_id`
- `work_authorship_evidence`: 논문 메타데이터, prior identity decision, anchor flags, coauthor IDs
- `raw_affiliation_units`: work별 정규화 기관·학과 단위

- `professor_departments` (선택): `professor_uid`, `institution_name`, `department`, `year`. 교수 명부 등 공식 기록의 소속 학과입니다. `--department-history`와 함께 학과 계보의 기준점이 됩니다.

학과 계보(선택): `--department-history DIR`의 `DIR`에는 korea-university-department-evolution의 `alluvial/<학교>.json`, `alluvial-en/_index.json`, `alluvial-en/<학교>.json`이 있어야 합니다. 저장소 체크아웃이나 빌드 출력(`out/`)을 그대로 쓸 수 있습니다.

읽기 전용·immutable 모드로 연결하므로 1차 판정은 입력 DB를 변경하지 않습니다.

`koad classify --openalex-id`는 `A123…`, `https://openalex.org/A123…`, `https://openalex.org/authors/A123…` 형식을 모두 받습니다. `professors.openalex_id`에 복수 ID가 함께 적힌 경우에도 각 `A…` 토큰을 분리해 선택합니다.

## 1차 JSONL 공통 키

- 식별: `professor_uid`, `professor_token`, `work_id`
- 서지: `publication_year`, `publication_date`, `title`, `topic_name`, `field_name`, `domain_name`
- 결과: `decision`, `confidence`, `recommended_action`, `score`
- 기준점: `debut_year`, `is_seed`
- 증거: `department_lineage`(true/false/null, 학과 계보 일치·충돌·중립), `core_coauthor_connected`, `institution_connected`, `department_compatible`, `topic_similarity`, `semantic_families`, `semantic_bridge_connected`, `graph_path_connected`, `orcid_exact`, `orcid_only`
- 감사: `prior_decision`, `reasons` (예: `single_coauthor_cross_field_discounted`, `path_only_via_single_cross_field_coauthor`)

`run_manifest.json`의 `professor_token_scheme`은 `hmac-sha256`(`KOAD_TOKEN_KEY` 사용) 또는 `sha256-unkeyed`입니다.

`decision`은 `true_paper|namesake_paper`, `recommended_action`은 `keep|drop|review`입니다.

## 교수 요약

`professor_identity_summary.jsonl`에는 기준 학과(`department_anchors`: `[학교, 학과]`, 계보 사용 시), seed 출처, 박사 추정 시작연도, 진짜 데뷔연도, seed work IDs, confidence별 논문 수가 저장됩니다. 입력 명부에는 있으나 논문 증거가 없는 교수도 `seed_source=no_works`로 남습니다.

## 최종 overlay

`final_identity_overlay.sqlite`의 `final_identity_decision`은 stage 1과 stage 2를 나란히 저장합니다. 원본 `work_authorship_evidence`와 결합할 때는 `professor_uid` 대신 공개 가능한 `professor_token` 매핑이 필요하므로, 내부 적용 파이프라인에서는 stage-1 DB의 `(professor_uid, professor_token)`을 사용해 조인합니다.
