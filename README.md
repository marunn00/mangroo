# MANGROO

공시·입찰·고시만 모으는 개인 리서치 화면입니다. `index.html` 하나가 GitHub Pages와 로컬 서버를 같이 씁니다.

로컬에서는 페이지와 API가 같은 주소라서 브라우저 교차 출처(CORS) 설정이 필요 없습니다. Pages에서는 API가 없으므로 화면 안의 예시 데이터로 내려앉습니다.

## 실행

저장소 루트에서:

```bash
python3 scripts/serve.py
```

브라우저에서 `http://127.0.0.1:8765/` 를 엽니다. 원장 데이터베이스가 비어 있으면 포함된 오프라인 스냅샷을 먼저 넣습니다.

수집만 돌릴 때:

```bash
python3 scripts/run_collect.py --offline
```

## 검사

```bash
python3 -m unittest discover -s tests -v
```

외부 패키지는 설치하지 않습니다. 비밀키는 `.env`에만 두고, `.env.example`만 저장소에 둡니다.
