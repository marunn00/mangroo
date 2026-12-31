# MANGROO

공시·입찰·고시 1차 출처의 달라진 사실(Δ)과 정정·반대 근거를 추적하는 개인 리서치 앱입니다. `index.html`은 과제 소개 페이지(동결)이고, `app.html`이 맥 발표(`LIVE`)와 청중 QR 최소 PWA(`SNAPSHOT`)를 겸하는 단일 실앱입니다.

로컬에서는 페이지와 10종 API가 같은 주소라서 브라우저 교차 출처(CORS) 설정이 필요 없습니다. Pages에서는 API가 없으므로 스냅샷(`assets/live_snapshot.json`)과 오프라인 폴백으로 내려앉습니다.

## 실행

저장소 루트에서:

```bash
python3 scripts/serve.py
```

브라우저에서 `http://127.0.0.1:8765/app.html` 을 엽니다. 원장 데이터베이스가 비어 있으면 포함된 오프라인 스냅샷을 먼저 넣습니다.

수집만 돌릴 때:

```bash
python3 scripts/run_collect.py --offline
```

AI Studio(AIS) 전수 검수·고도화 영속 팩을 최신 코드 기준으로 다시 뽑을 때:

```bash
python3 scripts/export_ais_pack.py
```

## 검사

```bash
python3 -m unittest discover -s tests -v
python3 scripts/doctor_repo.py
python3 scripts/validate_sources.py
```

기본 런타임은 Python 3 표준 라이브러리로 동작하며, 선택형 프론티어 오픈소스는 승인 설치 시 자동 활성화됩니다. 비밀키는 `.env`에만 두고, `.env.example`만 저장소에 둡니다.
