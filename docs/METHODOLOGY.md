# 동일인물 판정 방법론

## 1. 분석 단위와 전제

판정 단위는 `(professor_uid, OpenAlex work_id)`입니다. OpenAlex author ID와 ORCID는 관측값이지 정답 레이블이 아닙니다. 특히 흔한 동아시아 이름의 경우 한 author ID에 여러 연구자가 합쳐질 수 있으므로, 교수 이력에서 독립적으로 확인된 박사기관·박사연도·학과와 논문 연결망을 기준점으로 사용합니다.

## 2. 검증 seed와 진짜 데뷔연도

1. 박사연도 `Y`가 있으면 `[Y-5, Y]`를 박사 논문 탐색 구간으로 둡니다.
2. 이 구간에서 박사기관과 일치하는 논문을 찾습니다.
3. 기관명만 같은 것은 부족합니다. raw affiliation의 학과/연구단위가 교수의 기초분야와 맞거나, 학과가 누락된 경우 OpenAlex field가 허용 분야여야 합니다.
4. 가장 이른 해의 적격 논문을 seed로 정합니다. 같은 해에 공저자·기관·매우 가까운 주제로 연결된 논문도 seed cluster에 넣습니다.
5. 박사기관 seed가 없으면 분야 적합 prior-keep 논문으로 fallback하지만, 이 seed는 미검증으로 표시하며 후속 고립 논문을 자동 삭제하는 근거로 쓰지 않습니다.

이 규칙은 “같은 대학” 오류를 막습니다. 예를 들어 박사기관이 KAIST라도 물리학과 네트워크 논문은 seed가 될 수 있지만 기계공학과 신뢰성 논문은 seed가 될 수 없습니다.

## 3. 네 가지 독립 연결 증거

각 후보 논문에 대해 다음을 계산합니다.

1. **핵심 공저자 연결**: seed 공저자와 직접 겹치는가.
2. **기관 연결**: 박사기관 또는 검증된 재직기관과 일치하고 학과/분야도 모순되지 않는가.
3. **주제 거리**: 제목, OpenAlex topic/subfield/field/domain으로 만든 sparse TF-IDF 벡터와 seed centroid의 cosine similarity.
4. **논문군 경로**: 공저자, 분야가 맞는 기관, 동일 topic+시간 근접, 매우 높은 텍스트 유사도로 만든 그래프에서 seed에 도달하는가.

TF-IDF는 실행할 때 해당 교수의 전체 논문 집합에서 결정적으로 계산합니다. 여기에 `network_science`, `mathematical_biology`, `discrete_networks` 의미 계열 토큰을 더하고, 가까운 연도 논문 사이의 의미 계열 edge를 허용합니다. 따라서 mutualistic/fungal/ecosystem network가 앞선 통계물리·네트워크 논문군으로 이어질 수 있지만, 단지 제목에 network가 있다는 이유만으로 무선센서·SNS 논문을 연결하지는 않습니다. 의미 계열에는 primary·context 어간과 함께 `exclude` 어간을 둘 수 있으며, exclude 어간이 하나라도 있으면 그 계열에 넣지 않습니다. 기본 설정은 network 계열에 wireless·sensor·routing·cellular 등 통신 어간을 둡니다. 이것이 없으면 "large-scale wireless sensor networks"가 primary(network)와 context(scale)를 모두 만족해 연결 증거 두 개(의미 다리·graph 경로)를 얻고 자동 keep됩니다. 외부 임베딩 API를 호출하지 않아 같은 입력·설정이면 같은 결과가 나옵니다.

### 3.1 공저자 ID 하나만 공유하는 타 분야 논문

OpenAlex는 흔한 이름의 공저자 ID도 합칩니다. 그러면 동명이인의 논문 하나가 합쳐진 공저자 ID 하나로 seed에 붙고, 그 논문의 공저자를 따라 동명이인의 논문군 전체가 graph 경로를 얻습니다. 공개 릴리스 보정(규칙 1, 공개 논문 255,856편)에서도 공저자 1명 공유 + 분야 불일치 논문은 대부분 동명이인이었습니다. 그래서 다음과 같이 처리합니다.

- **핵심 공저자 할인:** seed와 공유한 공저자가 정확히 1명이고, 기관 연결이 없고, 주제가 멀고(`topic_similarity_far` 미만), 학과·분야가 충돌하면 `core_coauthor_connected`를 인정하지 않습니다(`single_coauthor_cross_field_discounted`).
- **graph 간선 제한:** 분야가 맞는 논문에서 분야가 충돌하고 주제가 먼 논문으로 가는 간선은 공유 공저자가 1명뿐이면 만들지 않습니다. 공저자 2명 이상, 기관·topic·의미 계열 간선은 그대로입니다.
- **자동 삭제 금지:** 할인된 논문과, 할인된 간선을 통해서만 닿는 논문(`path_only_via_single_cross_field_coauthor`)은 연결이 약하지만 0은 아니므로 high namesake로 자동 삭제하지 않고 review로 보냅니다.

즉 이 규칙은 잘못된 자동 keep을 review로 바꿀 뿐 새로운 자동 keep이나 drop을 만들지 않습니다. 합성 데이터 차분 시험(42,000여 편)에서도 이 규칙만 켰을 때 바뀐 판정은 keep→review뿐이었습니다.

## 4. 전공 간 거리 처리

분야 허용 목록은 `config/default.json`에 둡니다. 물리의 수학·컴퓨터과학, 수학의 물리·컴퓨터과학, 화학의 재료·생화학, 생물의 의학·환경·화학 등 자연스러운 확장은 허용합니다.

학과 충돌어(law, education, economics 등)는 단어 경계로 비교합니다. 부분 문자열로 비교하면 "Lawrence Berkeley National Laboratory"가 법학, "Key Laboratory of X (Ministry of Education)"·"교육부"가 교육학으로 읽혀 물리 논문이 학과 충돌로 자동 삭제됩니다. Ministry of Education·교육부·교육과학기술부는 학과가 아니라 지원 기관명이므로 비교 전에 지웁니다.

단순 분야 이름만으로 삭제하지는 않습니다. 네트워크과학에서 건축/건설 논문처럼 주제도 멀고, 핵심 공저자도 없고, 기관·학과도 연결되지 않으며, seed graph 경로도 없을 때 강한 동명이인 신호가 됩니다. `construction site`, `architectural design`, 법학·부동산 관련 소수의 명백한 문구는 설정 파일에 공개해 두며, 이 문구만으로 삭제하지 않고 네 연결 증거가 모두 없을 때에만 강한 충돌 근거로 씁니다. 반대로 이산수학↔네트워크과학, 생태계 동역학 모델링↔수리생물학은 주제 또는 graph 연결이 있어 보존될 수 있습니다.

### 4.1 학과 계보 (국내 대학)

`--department-history`에 [korea-university-department-evolution](https://github.com/Gahyoun/korea-university-department-evolution)의 정적 데이터(`alluvial/`, `alluvial-en/`, 대학알리미 학교별 학부(과) 리스트 2014–2026)를 주면, 연구자의 학과가 **그때 어떤 공식 이름이었는지**를 판정 근거로 씁니다.

1. **1차 판정**은 계보 없이 실행합니다.
2. **기준 학과(anchor)**: 1차에서 검증된 논문(박사 seed, high true)과 명부 기록(`professor_departments` 테이블, 있을 때)의 `(기관, 학과 표기, 연도)`를 그 해 전후의 공식 학과명(국문·대학알리미 영문)에 맞춥니다. 지지 가중치(명부·seed 2, high true 1)가 2 이상인 학과만 기준이 되어, 논문 한 편으로 학과를 정하지 않습니다.
3. **계보**: 기준 학과 노드와 그 조상·후손(연속·개명·통합·분리 링크)입니다. 통합 학부의 다른 전신(형제)은 넣지 않습니다.
4. **2차 판정**에서 같은 학교 논문의 학과 표기를 출판연도 기준 공식 이름과 비교합니다. 출판 지연을 고려해 [연도−2, 연도+1]의 이름을 인정합니다.
   - **일치**(`department_lineage=true`): 학과가 맞고 기관 연결이 성립하며, 독립 양성 증거 하나로 셉니다. 예: 2020년 물리학과→에너지과학과 개명 뒤 "Department of Energy Science" 논문은 일반 학과 패턴으로는 무관해 보이지만 본인 학과입니다.
   - **충돌**(`false`): 일치하는 표기가 없고, 그 해 같은 학교의 **다른 대계열** 공식 학과(물리학자에게 공학·의약 등)가 표기된 경우입니다. 학과 충돌로 처리되며, 다른 연결이 없을 때만 자동 삭제됩니다. 같은 대계열(수학물리학부의 수학전공, 화학과 겸임 등)은 동명이인과 동료를 구별할 수 없어 중립입니다.
   - **중립**(`null`): 기준 학과가 없는 학교, 공식 학과가 아닌 표기(연구소·센터), 적용 범위 밖의 연도입니다. 2014년 이전 논문은 2014년 이름과의 일치만 인정하고 충돌은 판정하지 않습니다.

분리된 author ID의 논문을 합치는 규칙 2(`accept_candidate`)도 계보를 받습니다. raw affiliation의 학과가 그 시기 본인 학과면 분야 조건 없이 회수하고(학제 연구), 같은 학교 다른 대계열 학과면 기관×시기가 맞아도 거부합니다(교내 동명이인).

사용한 데이터 버전(`data_version`)과 색인 지문은 manifest의 `department_history`에 남습니다.

## 5. confidence와 자동 행동

### high namesake → 자동 drop 후보

- 박사 취득 5년보다 이전인 논문, 또는
- 검증된 박사기관 seed보다 이르면서 모든 연결이 없는 논문, 또는
- 검증 seed가 있고 공저자·기관·주제·graph 연결이 모두 없으며 학과/분야 충돌까지 있는 논문.

### medium/low namesake → review

고립되었지만 학과 데이터가 없거나, seed가 fallback이거나, 주제 거리가 경계값인 경우입니다. 원본에서 삭제하지 않고 2차 판정 대상으로 둡니다.

### high/medium true → keep

seed 자체이거나, graph 경로와 공저자/기관 중 하나가 함께 있거나, 독립 양성 증거가 둘 이상인 경우입니다.

### low true → review

일부 연속성은 있으나 자동 보존하기에 증거가 약한 경우입니다.

## 6. ORCID 규칙

ORCID exact는 `+1` 보조 점수일 뿐입니다. 공저자·기관·주제·graph 중 독립 연결이 하나도 없으면 `orcid_only=true`가 되며 ORCID 때문에 자동 keep되지 않습니다. 이는 잘못 합쳐진 OpenAlex 저자 레코드에 ORCID가 전파되는 상황을 방어합니다.

## 7. 연구년·겸임·복수 소속

논문 identity와 career employment는 분리합니다. 서로 가까운 우편번호의 대학·연구소 동시 소속, 연구년 방문기관, 겸임기관은 공저자/논문군 연속성이 있으면 삭제 사유가 아닙니다. 이 라이브러리는 논문을 판정하며 재직 이력을 단독으로 삭제하지 않습니다.

## 8. 2차 CLI 판정

1차 review만 외부 CLI로 보낼 수 있습니다. prompt에는 실명·ORCID·OpenAlex work ID·교수 토큰을 넣지 않고 분야, 박사기간, 검증 seed 제목, 후보 제목·topic, 네 가지 증거와 1차 이유만 담습니다. work ID는 OpenAlex에서 바로 저자 명단으로 이어지고 토큰은 여러 prompt를 한 사람으로 묶으므로, 둘은 응답을 로컬에 기록하는 데만 씁니다. 다만 논문 제목은 검색으로 저자를 찾을 수 있으므로 prompt가 완전한 익명은 아닙니다.

교수 토큰은 `KOAD_TOKEN_KEY` 환경변수가 있으면 HMAC-SHA256, 없으면 이전과 같은 키 없는 SHA-256입니다. 키 없는 토큰은 `professor_uid` 형식을 아는 사람이 후보 uid를 해시해 역산할 수 있습니다. 어떤 방식이 쓰였는지는 manifest의 `professor_token_scheme`에 남고, 키 자체는 어디에도 기록하지 않습니다. 같은 실행의 stage 1·2·overlay는 같은 키를 써야 합니다.

- 단일 provider: `high`만 review 해소에 사용하고 최종 confidence는 `medium`으로 제한합니다.
- 복수 provider: 다수결을 사용합니다. 다수 판단이 모두 medium 이상이면 최종 `high`가 될 수 있습니다.
- 동률/충돌: review 유지.

## 9. 재현성과 감사

- 입력 DB SHA-256, 라이브러리 버전, 설정 전체, 실행 시각을 manifest에 저장합니다.
- 각 논문에는 점수뿐 아니라 원인 코드 배열을 저장합니다.
- 진짜 논문, 동명이인 논문, review를 각각 JSONL로 저장합니다.
- 원본 DB를 직접 지우지 않고 overlay DB에서 최종 행동을 관리합니다.
- 설정 임계값을 바꾸면 새 output 디렉터리에 다시 실행해 전후 결과를 비교합니다.

## 10. 공개 릴리스 단계 규칙

이 문서의 판정 뒤에, 공개 릴리스가 실제로 내보낼 논문에 경력 일관성 규칙·추가 author ID 회수 규칙·명시적 결정을 적용합니다. 정의, 보정 근거(공개 논문 255,856편 전수), 알려진 한계는 [RELEASE_RULES.md](RELEASE_RULES.md)에 있습니다.

## 11. 한계

raw affiliation의 학과가 없고 topic도 부정확한 단독 논문, 이름이 같은 두 연구자가 같은 기관·유사 분야에 있었던 경우, 경력 초기에 공저자 단절이 큰 분야 전환은 자동 판정 한계입니다. 이런 사례는 confidence를 낮추고 review로 남기는 것이 기본 정책입니다.
