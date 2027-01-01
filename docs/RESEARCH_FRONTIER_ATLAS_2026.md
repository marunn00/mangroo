# MANGROO 2026 프론티어 리소스 아틀라스

망루가 먼저 보강할 것은 기사 수가 아니라 **발표 원문을 찾는 경로와 예측 당시 알 수 있었던 값을 복원하는 기록**이다. 검색 결과가 많아도 한 발표를 옮긴 기사라면 근거는 하나다.

2026-12-29 기준. 아래의 확인 범위는 공식 문서, 라이선스, 공개 기사와 기존 실측 기록이다. 계정별 잔여량이나 실제 호출 성공을 확인한 결과는 아니다. 코드 이용권, 서비스 호출권, 원문·사진 재사용권을 구분했다. 수치가 확인되지 않은 한도는 무제한으로 간주하지 않는다.

## 1. 기존 자산과 여덟 가지 공백

[기획 정본 10~12·39~44·74~77행](MANGROO_MASTER_SSOT.md#L10-L12)의 원문 우선, 정정 추적, 오프라인 유지 원칙과 [결정 기록 100~107행](DECISION_LOG_VERBATIM.md#L100-L107)을 기준으로 삼았다. 이전 정본의 미설치 목록은 당시 상황이다. 12월 29일 v2 작업에서 확인한 자료와 구분한다.

이날 백필 후 검색 대상은 공시 63건, HN 250건, Exa 100건으로 총 413건이었다. HN 중 AI·반도체 분류는 170건이었다. 국내 12개사의 2023~2025년 매출·영업이익·순이익 108개 값은 별도 재무 자료다. 기사 수에 합산하지 않는다. 기존 검색 색인, 원문 추출, 재무 비교, 연도표, 정적 예시를 유지한다.

표 1은 기존에 고정된 분류가 아니라 이번 조사에서 구분한 여덟 공백이다. 각 행에 주된 해결책 하나를 배정했다. 나머지 두 리소스 묶음은 중복 집계하지 않고 공통 보조 수단으로 분리했다.

| 표 1. 공백 | 현재 놓치는 차이 | 전담 리소스 | 망루에서 달라질 판단 |
|---|---|---|---|
| G1 해외 기업 공시 | 국내 공급사 실적과 해외 고객사의 투자 계획 | ① SEC EDGAR | 거래 상대의 공시에서 직접 확인한 범위만 파급 근거로 제시 |
| G2 국내 실물 지표 | 기업 매출과 국가 수출, 원화와 달러 | ② 국내 공식 통계 | 동일 품목·기간·통화로 맞춘 값만 비교 |
| G3 발표 시점 | 당시 발표치와 나중에 고친 수치 | ③ FRED·ALFRED | 예측 영수증에 최초 발표와 최신 개정값을 나란히 표시 |
| G4 보도 독립성 | 전재량과 독립 취재량 | ④ Media Cloud | 같은 발표를 옮긴 매체를 한 근거로 묶고 미수집 영역을 구분 |
| G5 국외 반론 | 다른 언어로 쓴 재인용과 독자 취재 | ⑤ Guardian | 반대 결론이 아니라 전제를 바꾸는 국외 근거를 선별 |
| G6 AI 평가 | 개발사 자체 시험과 외부 독립 측정 | ⑥ Artificial Analysis·Epoch AI·OWID | 시험 조건과 평가 주체가 다른 순위는 합치지 않음 |
| G7 기검증 주장 | 유사 문장의 기존 판정과 이번 발언의 진위 | ⑦ Fact Check·ClaimReview | 발언자·시점·대상이 같은 검토문만 연결 |
| G8 첨부 근거 | 웹 본문과 첨부 표의 단위·각주 | ⑧ MarkItDown | 숫자에서 원본 문서의 표와 해당 셀로 복귀 |

⑨는 G1·G8의 문서 간 연결을, ⑩은 G2·G4·G5의 공급자 교체와 자료 발견을 돕는다. 어느 쪽도 사실을 입증하는 독립 출처로 세지 않는다.

## 2. 열 가지 리소스의 이용 조건

표 2의 번호는 표 1의 전담·보조 구분과 같다. 한 묶음 안에서도 운영자와 약관이 다르면 행을 나눴다. MCP는 분석 도구가 외부 서비스를 호출하는 연결 규격이다. 연결 도구의 라이선스는 원천 자료의 허가 범위를 넓히지 않는다.

| 표 2. 리소스·근거 | 라이선스와 무료 범위 | 제약 | 망루 적용 지점 |
|---|---|---|---|
| ① [EdgarTools](https://github.com/dgunning/edgartools/blob/main/pyproject.toml) · [SEC EDGAR](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) | 라이브러리 MIT. SEC 공개 조회는 무료·키 불필요. [초당 최대 10회](https://www.sec.gov/os/accessing-edgar-data) | 요청자와 연락처를 명시한다. 표준 재무 데이터에는 기업 자체 확장 항목이 빠질 수 있다. 공개 조회와 첨부물 전재는 별개다. | 기업 식별번호·접수번호·보고기간으로 10-K·10-Q와 정정본을 연결한다. 공급망 계약은 원문 주석까지 확인한다. |
| ② [한국은행 ECOS](https://ecos.bok.or.kr/api/) | [연결 도구 문서](https://github.com/NomaDamas/k-skill/blob/main/bok-ecos-stats/instruction.md)는 무료 발급과 공개 예시의 요청당 10행 제한을 안내한다. | 은행의 정식 일일 한도와 재배포 약관 원문은 직접 확인하지 못했다. 통계 작성기관별 재사용 권리를 확인하기 전에는 링크만 제공한다. | 금리·물가·국민소득을 통계표와 항목 코드로 찾는다. [한국은행 2026년 11월 경제전망](https://www.bok.or.kr/portal/bbs/B0000502/view.do?nttId=11067101&menuNo=200690)의 2027년 성장률 4.1%는 실적이 아니라 당시 전망이다. |
| ② [KOSIS](https://kosis.kr/openapi/introduce/introduce_02List.do) | 무상 원칙, 출처 표기 의무. 공지된 예외 외 상업 활용 허용. 별도 서비스 없이 원자료를 그대로 유료 제공하는 것은 금지 | [2026년 3월 5일 변경 공지](https://kosis.kr/openapi/community/community_01Detail.do?p_id=49)는 HTTPS 전용·분당 1,000회다. [서비스 소개](https://kosis.kr/openapi/introduce/introduce_01List.do)는 분당 200회, 일반 조회당 4만 셀로 안내한다. | 적용 범위가 명확해질 때까지 더 낮은 한도를 기준으로 삼는다. 산업별 생산·고용의 항목, 계절 조정 여부, 기준연도와 주기를 맞춘다. |
| ② [한국수출입은행 환율](https://www.data.go.kr/data/3068846/openapi.do) | 무료·자동 승인. 공공데이터포털은 트래픽을 기관 정책에 맡긴다. 고정 일일 한도와 재배포 범위 미확인 | 새 요청 도메인은 `oapi.koreaexim.go.kr`이다. 기관 홈페이지 주소와 구분한다. | 달러 수출액의 원화 환산에는 적용일·기준환율·통화 표시 단위를 병기한다. 휴일 결측을 0원으로 채우지 않는다. |
| ② [korea-public-data-mcp](https://github.com/hjsh200219/korea-public-data-mcp) | [패키지 선언은 ISC](https://github.com/hjsh200219/korea-public-data-mcp/blob/master/package.json). 별도 허가문은 확인하지 못했다. 원천 API의 한도를 따른다. | 이름이 비슷한 `korean-public-data-mcp`와 다른 저장소다. ECOS·KOSIS까지 포괄하는 단일 창구로 간주하지 않는다. | 공시·환율 조회 도구를 나누는 방식만 참고한다. 비공식 수집 기능과 원격 실행은 채택하지 않는다. |
| ② [k-skill](https://github.com/NomaDamas/k-skill/blob/main/LICENSE) | 기본 MIT, [프록시 AGPL-3.0](https://github.com/NomaDamas/k-skill/blob/main/packages/k-skill-proxy/LICENSE). 공유 프록시의 무료 요청량은 미확인 | [KOSIS 일반 조회](https://github.com/NomaDamas/k-skill/blob/main/kosis-stats/instruction.md)는 기본적으로 외부 프록시를 거친다. 직접 조회와 한도·정보 전달 범위가 다르다. | 통계표 검색, 항목 설명, 수치 조회 순서만 참고한다. 관심 기업 목록이나 기사 본문을 공유 프록시에 보내지 않는다. |
| ③ [FRED v2](https://fred.stlouisfed.org/docs/api/fred/v2/index.html) · [ALFRED](https://fred.stlouisfed.org/docs/api/fred/alfred.html) | 무료 키. [v2 초당 2회](https://fred.stlouisfed.org/docs/api/fred/v2/errors.html), [v1 분당 120회](https://fred.stlouisfed.org/docs/api/fred/errors.html) | [이용약관](https://fred.stlouisfed.org/legal/)상 AI 개발·훈련 금지와 제3자 저작권 제한이 있다. 망루의 모델 입력과 재배포용 저장은 보류한다. | v2는 발표 묶음의 전체 이력 조회다. 과거 시점의 공개값은 [v1 관측치](https://fred.stlouisfed.org/docs/api/fred/series_observations.html)의 `vintage_dates`로 구별한다. |
| ③ [공식 FRED MCP](https://fred.stlouisfed.org/help/data/connecting-fred-to-ai-services/FRED-MCP-Connector) | 공식 약관을 따르는 무료 원격 서비스. 별도 계정 필요, API 키 불필요. 정량 한도 미확인 | 비공식 공개 소스 서버와 다르다. 커넥터를 통한 대화형 조회가 자료의 장기 보관 허가는 아니다. | 계열명·단위 확인용이다. ALFRED의 과거 발표치 조회를 대체하지 않는다. |
| ④ [Media Cloud 2.0](https://www.mediacloud.org/documentation/search-api-guide) | [클라이언트 Apache-2.0](https://github.com/mediacloud/api-client/blob/main/LICENSE). [기본 주 4,000회, 일부 경로 분당 2회](https://www.mediacloud.org/documentation/faqs) | 기사 전문은 제공하지 않는다. 매체별 수집 시작일이 다르다. 상업 이용 허용 범위는 미확인이다. | [기간별 보도 비중](https://www.mediacloud.org/documentation/search-tool-guide)과 URL을 기존 Exa 결과와 대조한다. 수집 전 기간을 보도 0건으로 표시하지 않는다. |
| ⑤ [The Guardian Open Platform](https://open-platform.theguardian.com/access/) | 비상업 개발 키로 기사 텍스트 초당 1회, 하루 500회. 상업 이용은 별도 계약 | [약관 5·6조](https://www.theguardian.com/open-platform/terms-and-conditions)상 24시간 이내 재조회·교체 또는 삭제. 편집·번역·AI 활용·데이터 마이닝 금지 | 국외 독자 취재를 사람이 원문에서 비교한다. 별도 허가 없이 자동 수집·분석하거나 정적 예시에 넣지 않는다. |
| ⑥ [Artificial Analysis](https://artificialanalysis.ai/api-reference) | [무료 등급 고정 24시간당 100회](https://artificialanalysis.ai/data-api/docs). 로그인한 MCP 도구는 200회. 출처 링크 필수 | 같은 범위의 한도를 공유한다. 미측정값은 0점이 아니다. 상용 자료와 이용 조건은 별도다. | 모델과 개발사의 고유 식별자, 평가판, 추론 설정, 측정일이 일치할 때만 그록 등 개발사 발표와 비교한다. |
| ⑥ [Epoch AI](https://epoch.ai/data/ai-models) · [Our World in Data](https://ourworldindata.org/faqs) | 자체 자료는 각각 CC BY와 CC BY 4.0. 공개 CSV와 [차트 메타데이터](https://docs.owid.io/projects/etl/api/chart-api/)는 무료다. 고정 호출량 미확인 | 외부 평가와 문제·정답은 원저작자의 조건을 따른다. [Epoch 평가 목록](https://epoch.ai/data)에는 자체 측정과 외부 보고가 섞여 있다. | [OWID 학습 연산량](https://ourworldindata.org/grapher/artificial-intelligence-training-computation)은 직접 보고와 추정치를 구분한다. 원자료가 Epoch이면 두 기관을 독립 근거 두 개로 합산하지 않는다. |
| ⑦ [Google Fact Check Tools API](https://developers.google.com/fact-check/tools/api/reference/rest/v1alpha1/claims/search) · [ClaimReview](https://schema.org/ClaimReview) | [Google 약관 5조](https://developers.google.com/terms)과 검증기관별 권리 적용. 고정 무료량 미확인. 기본 10건은 페이지 크기다. | 허가·법적 근거 없이 응답을 영구 저장하지 않는다. [Data Commons 기존 다운로드 주소](https://datacommons.org/factcheck/download)는 조사일에 Google 도구로 이동했다. 별도 무료 일괄 배포를 전제하지 않는다. | 발언일과 판정일을 따로 대조한다. 검토기관·발언자·원래 등급·근거 URL을 확인한다. 검색 실패는 ‘기존 검토 미발견’이지 사실 판정이 아니다. |
| ⑧ [microsoft/markitdown](https://github.com/microsoft/markitdown) | [MIT](https://github.com/microsoft/markitdown/blob/main/LICENSE). 로컬 변환 자체에 서비스 호출 한도 없음 | 형식별 추가 의존성이 있다. 변환문은 원본 배치나 병합 셀을 보증하지 않는다. | 기사 HTML은 기존 추출기를 유지하고 PDF·문서·스프레드시트 첨부에 한정한다. HWP·HWPX 지원을 전제하지 않는다. |
| ⑨ [LightRAG](https://github.com/HKUDS/LightRAG/blob/main/LICENSE) · [RAG-Anything](https://github.com/HKUDS/RAG-Anything/blob/main/LICENSE) | 두 저장소 코드 모두 MIT. 자체 실행 횟수 제한과 외부 모델 비용은 별개다. | 그래프의 관계는 추출 결과이며 직접 증거가 아니다. 파서·모델별 권리와 실행 자원이 추가로 필요하다. | 전자는 공시와 기사 사이의 기업·사건 관계 후보를 찾고 후자는 표·그림과 설명을 연결한다. 기존 문서 검색으로 답이 나오는 질의는 그대로 둔다. |
| ⑩ [OpenBB·OpenBQ](https://openbq.org/news/a-new-home-for-openbb-projects.html) | 현 [OpenBB 저장소 Apache-2.0](https://github.com/openbq-org/OpenBB/blob/develop/LICENSE). 로컬 도구 자체는 무료 | [공급자별 모듈](https://docs.openbb.co/odp/python/extensions/providers)이 데이터에 연결한다. 무료량·인증·재배포 조건도 각각 다르다. | 제공처가 바뀌어도 기업·기간·단위·출처가 유지되도록 변환 경계만 참고한다. |
| ⑩ [Marginalia Search](https://about.marginalia-search.com/article/api/) | [엔진 AGPL-3.0 이상](https://github.com/MarginaliaSearch/MarginaliaSearch/blob/master/LICENSE.md). 비상업 무료 API는 CC BY-NC-SA 4.0 | 공용 시험 한도는 공유되며 정량 상한은 미확인이다. 요청당 최대 100개는 결과 수다. 상업 이용은 별도 계약이다. | 전문 분야의 소규모 매체·기관을 발굴한다. 돌아온 웹페이지의 권리와 근거는 원사이트에서 확인한다. |
| ⑩ [Openverse](https://docs.openverse.org/terms_of_service.html) | [코드 MIT](https://github.com/WordPress/openverse/blob/main/LICENSE). [공개 설정 기본값](https://github.com/WordPress/openverse/blob/main/api/conf/settings/rest_framework.py)은 익명 검색 하루 10회, 일반 인증 분당 100회·하루 10,000회 | 운영 한도는 별도다. 카탈로그 대량 수집 금지. 작품마다 저작자·원본·라이선스·변경 허용 여부를 확인하고 서비스 이용 사실과 비보증을 고지한다. | 사진이 없을 때만 ‘설명용 이미지’로 분리한다. 사건 현장·기사 원본으로 표시하지 않는다. 이용권을 확인할 수 없으면 사진 없이 출처 링크만 남긴다. |

### 도입 판단을 바꾸는 예외

- **평가 자료.** [Artificial Analysis 데이터 약관](https://artificialanalysiscdn.com/legal/ProDataPlatformTerms.pdf)은 원시 데이터 재배포·경쟁 제품 개발·모델 학습을 제한한다. 무료 조회를 고객용 순위표 재게시 권한으로 해석하지 않는다. 망루에서는 평가 방법과 원문 링크를 우선한다.
- **문자 인식.** [MarkItDown의 선택 플러그인](https://github.com/microsoft/markitdown/blob/main/packages/markitdown-ocr/pyproject.toml)은 [PyMuPDF의 AGPL-3.0](https://github.com/pymupdf/PyMuPDF/blob/main/COPYING)을 별도로 검토해야 한다. 일반 텍스트 추출과 스캔 문서 인식을 하나의 MIT 패키지로 간주하지 않는다.
- **복합 문서 검색.** [RAG-Anything 의존성](https://github.com/HKUDS/RAG-Anything/blob/main/pyproject.toml)은 `lightrag-hku<1.5`로 제한된다. Python 3.13에서는 MinerU 3 계열도 요구한다. [MinerU 추가 약관](https://github.com/opendatalab/MinerU/blob/master/LICENSE.md)은 제3자 대상 온라인 서비스에 사용 사실 표시를 요구한다. 계열사 합산 월간 이용자 1억 명 또는 월 매출 2천만 달러를 초과하면 별도 상용 허가가 필요하다. 두 검색 도구의 최신판을 함께 설치할 수 있다고 전제하지 않는다.

## 3. 기사에서 원문까지의 대조 사례

**반도체 수출 전망.** [연합뉴스의 2027년 산업 기상도 보도](https://www.yna.co.kr/view/AKR20261228061100003)는 대한상의와 업종별 협회 조사에 근거한다. 2026년 5,200억 달러는 추산, 2027년 6,700억 달러는 전망, 약 29%는 예상 증가율이다. 셋을 독립된 실적 세 건으로 세지 않는다. 사용자가 증가율을 바꿔 얻은 값은 별도 가정이다. 기사 사진에는 재판매 및 데이터베이스 수록 금지 표시가 있다. 출처 표기만으로 저장 권한이 생기지 않는다.

당시 망루가 연결한 산업연구원 보고서는 비교 자료다. 대한상의 해당 발표 원문을 이번 조사에서도 직접 확인하지 못했으므로 ‘발표 원문 미확보’로 남긴다. [산업통상부의 2025년 연간·12월 수출입 동향](https://www.motir.go.kr/kor/article/ATCL3f49a5a8c/171403/view)은 연간 실적의 발행처와 첨부 형식을 확인하는 선례다. 2027년 전망의 실현 여부를 2025년 실적으로 판정할 수 없다.

**기업의 회계연도.** [NVIDIA의 2025 회계연도 10-K 표지](https://www.sec.gov/Archives/edgar/data/1045810/000104581025000023/nvda-20250126.htm)는 결산일을 2025년 1월 26일로 적는다. 국내 기업의 2025년 12월 결산 실적과 같은 해로 묶으면 비교 기간이 다르다. 워터폴의 각 막대에 실제 시작일·종료일과 연결 범위, 원통화를 유지한다.

**개정 통계.** [ALFRED의 공식 사례](https://fred.stlouisfed.org/docs/api/fred/alfred.html)에서 미국의 1990년 1월 실업률은 1990년 2월 2일 발표 당시 5.3%였고, 1996년 3월 8일에 5.4%로 개정됐다. 1990년 기사를 최신값만으로 오보 처리하면 안 된다. [FRED의 GDP](https://fred.stlouisfed.org/series/GDP)도 계절 조정한 연율 기준 명목 금액이지 실질 성장률이 아니다. [ALFRED의 같은 계열](https://alfred.stlouisfed.org/series?seid=GDP)과 [미국 경제분석국의 발표 이력](https://www.bea.gov/data/gdp/gross-domestic-product)을 대조할 때는 단위·발표일·개정 차수를 먼저 맞춘다.

## 4. 다섯 가지 구조 개선 추론

다음은 자료에서 도출한 설계 제안이다. 이미 적용한 기능이나 성능 개선 실측치가 아니다. 순서는 잘못된 판정을 직접 막는 항목부터 정했다.

1. **원문과 비교 자료의 분리.** 기관명이 같아도 문서번호·발표일·조사 대상이 다르면 원문이 아니다. ‘1차 원문 직행’은 발표 기관의 해당 문서에만 붙인다. 없으면 비교 자료로 내리고, 같은 보도자료를 인용한 기사들은 출처 감사 보드에서 한 묶음으로 센다. 기사 수와 독립 근거 수를 따로 보여 준다.
2. **예측 영수증의 시점 고정.** 예측 주체·발언일·목표 기간·단위·당시에 공개된 자료를 고정한다. 최초 실적과 이후 개정값은 별도로 연결한다. 기간이 끝나지 않았거나 비교 기준이 다르면 ‘판정 보류’다. 과거 문장과 현재 기사에서 숫자가 겹친다는 이유로 적중 처리하지 않는다.
3. **수치와 표의 역추적.** 공시 접수번호 또는 통계표 식별자에 원문 위치, 행·열, 배율, 통화, 각주를 붙인다. 화면에서는 원문값·발표자 추산·전망·사용자 계산을 구분한다. 비교표에 조건이 맞는 전후 값이 없으면 원문 인용으로 돌아간다. 빈 칸을 0으로 바꾸거나 다른 지표로 메우지 않는다.
4. **파급 경로와 반론의 분리.** 기업과 산업이 함께 언급됐다는 사실은 관계 후보일 뿐이다. ‘설비투자 확대 → 전력 수요 → 저장장치 발주’의 각 구간마다 별도 근거가 있어야 한다. 발주 자료가 없으면 마지막 구간은 가설로 표시한다. 반론은 정정·사실 반박·전제 반박·의견으로 나누고 기존 주장을 대체하는 것은 정정뿐이다.
5. **자료별 이용권과 장애 대응.** 조회·보관·재배포·모델 입력의 허용 여부를 따로 기록한다. 권한이 불분명하면 원문 링크만 남긴다. 허용된 자료만 기존 검색 색인과 정적 예시에 넣는다. 모델 한도 소진 시 근거 발췌와 저장 시점을 보여 주고, 저장된 세 관점 보고서를 새 전문가 토론으로 표시하지 않는다.

## 5. 배제와 보류

| 표 3. 대상 | 결정과 사유 |
|---|---|
| [NewsAPI.org Developer](https://newsapi.org/pricing) | 개발·시험용 무료 등급은 하루 100건, 기사 24시간 지연, 과거 한 달 검색, 브라우저 교차 출처 요청은 로컬 환경으로 제한된다. 공개 서비스와 6~12개월 대조에는 쓰지 않는다. |
| OpenBB 전체 스택 | 국내 공시·검색·도표가 이미 있어 플랫폼 전체를 추가하면 공급자 설정과 의존성 관리가 중복된다. 데이터 제공처를 교체하는 구조만 참고한다. |
| 네이버 검색 API·나무위키·전재 미러 | [기획 정본의 제외 규칙](MANGROO_MASTER_SSOT.md#L12)과 기존 수집 제한을 유지한다. 네이버 검색 API는 2026년 9월 특약 대상이다. 나무위키 수집과 `collector.com.tr` 등 미러는 검색 대행 도구의 결과에서도 제외한다. |
