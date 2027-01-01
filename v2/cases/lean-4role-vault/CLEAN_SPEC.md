# 경량 근거 저장 실험 v1
운영 DB는 집계만 허용한다. 실험에는 같은 공개 records 전체를 쓴다. 기존 서비스와 파일은 바꾸지 않는다.
기준선: 현재 SQLite records + terms, FP32 코사인. 벡터 생성은 양쪽 지연에서 제외한다.
별도 파일: 무손실 본문 압축과 정확 중복만 공유, 독립 출처 메타데이터, FTS5, 전체 차원 Int8.
공개 색인의 rowid가 로컬 키다. 한 URL에 여러 연표 사건이 있으므로 URL만으로 병합하지 않는다.
입력은 dict(id:int,provider,day,title,excerpt,url,vector:bytes) 목록. vector는 기존 384차원 little-endian float32.
backend/lean_vault.py: build(path,rows) 한 번의 새 파일 생성. 기존 파일 덮어쓰기 금지. 실패 시 미발행.
load(path) -> ids, matrix. NumPy 정수 ID, 2차원 int8 배열. search(ids,matrix,query,k) -> int ID 리스트.
get(path,id) -> 원래 필드 dict(벡터 제외). lexical(path,match,k) -> int ID 리스트. SQL 매개변수 사용.
backend/role_vault.py: select(query, rows, scores) -> dict[int,dict]. query는 제목 문자열.
rows는 동일 공개 dict 목록, scores는 id별 코사인 점수. 반환은 모든 id별 {roles:list[str], selected:str|None, reason:str}.
ANCHOR는 질의별 시간 방향 그래프 중심성, PINPOINT는 관련 공시, BRIDGE는 서로 다른 개념을 잇는 근거,
COUNTERWEIGHT는 전제 제한이나 반대 증거 후보. 못 채우면 보류한다. 판정 생성 금지. 같은 문서 재선택 금지.
기존 공개 관계 태그 사용 가능. 기사별 ID·도메인 정답표나 평가 문구를 분류기에 넣지 않는다.
평가: 자기 URL 제외. 양쪽 최대 4건. 2개 실제 기사. 동일 분류기로 각 역할 합집합과 선택 수, 출처 수 비교.
별도로 사전 고정한 본문 단서로 사건·일차 근거·연결·제약의 인용 가능한 내용과 한계를 확인한다.
반도체: 대한상의 업종 등급, 공시 실적, 전력 공급 제약, 메모리 가격 하락 또는 공급 변화.
그록: 순위와 평가 방식, 원 시험기록 유무, 산업 인프라 연결, 외부 검증 또는 업무 적용 한계.
속도: 같은 질의 및 스레드 조건, 예열 후 p50/p95. Recall@10은 FP32 상위 10개와 겹친 비율이다.
정확성: 원문 복원, FTS 일치, 차단, 실패 재실행, 독립 근거 부족과 빈 역할. 단일 작성·불변 파일로 교착을 피한다.
실행: v2에서 ../.venv313/bin/python -B -m backend.vault_benchmark
회귀: 상위에서 .venv313/bin/python -B -m unittest discover -s v2/backend/tests
