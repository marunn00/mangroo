# 뼈대 카드: lean-4role-vault

작성일: 2026-12-31

- 우리 앱만의 역할(차별점): 저장량과 근거 손실을 같은 공개 기사로 비교한다.
- 채택 뼈대: backend/journal_index.py, backend/journal_search.py
- 채택 수준: pattern-only
- 라이선스: 내부 소스, SQLite 공개 도메인, NumPy BSD, Python 표준 라이브러리
- 그대로 가져오는 것: URL 차단, 384차원 인코더, 공개 색인과 정정 순위
- 바꾸는 것: 별도 압축 색인과 근거 역할별 인출 실험. 서비스 DB는 변경하지 않는다.

## 후보

| 후보 | 인기 | 라이선스 | 최근 활동 | 허용 수준 | 판정 |
|---|---|---|---|---|---|
| journal-retrieval | 내부 | 기존 | 현재 | 직접 사용 | 채택 |
| awesome-python | 목록 | 미확정 | 미검토 | 참조 | 저장 구현이 아님 |
