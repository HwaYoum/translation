# 판결문 번역·검수 시스템

> 외부 반출이 불가한 법률 문서를 **자체 DB와 GPU 서버에서만** 처리하는 번역·대조 검수 시스템
> 업로드부터 검수, 다운로드까지 문서가 외부로 나가지 않습니다.

해외 대학 연구실과의 공동 연구 과제로 개발했습니다. 한림대학교 지능형의사결정시스템 연구실 (LIT LAB)

---

## 📌 왜 만들었나

공동 연구에 쓰는 판결문은 **비공개 문서라 외부 전송이 불가능**합니다. DeepL이나 Google 번역 같은 상용 API는 문서를 외부 서버로 보내기 때문에 애초에 선택지가 아니었습니다.

그렇다고 번역 품질을 포기할 수도 없었습니다. 법률 문서는 사건번호 하나, 금액 숫자 하나가 틀어지면 문서 전체의 신뢰가 무너집니다.

그래서 **추출부터 번역, 검수까지 전 과정을 로컬 GPU 서버에 올리고**, 연구진이 원문과 번역문을 블록 단위로 직접 대조할 수 있는 화면을 만들었습니다.

---

## 🔄 3단 파이프라인

```
PDF 업로드
   │
   ├─ ① MinerU ──────────── 레이아웃 인식 블록 추출
   │                        (본문 · 표 · 각주 구조 보존)
   │
   ├─ ② Gemma4 ──────────── 섹션별 문맥 생성 + 자료 유형 분류
   │                        1~2문장, 인명 제외
   │                        판결문 / 선례 / 변론서 / 증거 등 9종
   │
   └─ ③ TranslateGemma ──── 문맥을 함께 넣어 블록 단위 번역
                            sv → en / ko
   │
   ▼
블록 정렬 → 좌우 동기 스크롤 대조 화면 → 검수 → 다운로드
```

### ② 단계가 핵심입니다

블록 단위로 쪼개 번역하면 **앞뒤 맥락이 끊겨 용어가 흔들립니다.** 같은 단어가 문단마다 다르게 번역되는 문제입니다.

그래서 번역 전에 Gemma4가 해당 섹션의 문맥을 1~2문장으로 요약해 **번역 프롬프트에 함께 넣습니다.** 프롬프트는 "뒤따를 번역의 중의성 해소에 유용한 사실만" 쓰도록 지시하고, **인명은 넣지 않도록** 명시합니다.

동시에 그 섹션이 판결문인지 증거인지 변론서인지를 신뢰도 점수와 함께 분류해, 문서 종류에 맞는 번역 톤을 잡습니다.

---

## 🛡 번역 훼손 자동 검증

번역 과정에서 법률 식별자나 수치가 바뀌면 문서의 의미 자체가 달라집니다. 번역 결과를 그대로 받아들이지 않고 두 단계로 확인합니다.

| 검사 | 내용 |
|---|---|
| **식별자·수치 대조** | 사건번호 · 판례번호 · 금액 같은 값이 원문과 번역문에 **그대로 남아 있는지** 대조. 하나라도 달라지면 경고 |
| **분량 이상 감지** | 번역문 길이가 원문의 0.25~4배를 벗어나면 경고, 8배를 넘어서면 **번역을 반려하고 다시 돌립니다** |

식별자가 바뀐 경우는 번역을 멈추지 않고 **검수자에게 어디를 봐야 하는지 표시합니다.** 의미가 실제로 훼손됐는지는 사람이 판단합니다.

---

## 🖥 검수 화면

- **블록 단위 정렬** — 원문 블록과 번역 블록이 1:1로 붙습니다
- **좌우 동기 스크롤** — 한쪽을 내리면 반대쪽이 같은 위치를 따라갑니다
- **수정 이력** — 검수자가 고친 내용을 리비전으로 보관합니다
- **재시도** — 추출이 실패한 문서는 PDF를 다시 올리지 않고 그 자리에서 재실행합니다

---

## 🔐 접근 통제와 감사

비공개 문서를 다루는 시스템이라 **누가 무엇을 열어봤는지 남깁니다.**

- 초대 코드 기반 가입 + 세션 인증, Google 로그인 연동
- 프로젝트·문서 단위 소유권 관리
- 문서 열람·처리 이력을 `AuditEvent`로 기록, 관리자 화면에서 조회
- **감사 API 응답 필드를 화이트리스트로 제한** — 원문 텍스트·저장 경로·자격증명은 과거 기록에 남아 있어도 밖으로 나가지 않습니다
- 내부 서비스 URL은 loopback과 터널 호스트로만 허용 (`_validate_private_service_url`). 실수로 외부 주소를 넣으면 서버가 기동되지 않습니다

---

## ⚡ 공용 GPU 운용

모델이 올라간 GPU 서버를 여러 연구원이 함께 씁니다. 항상 띄워두면 다른 작업이 막히고, 매번 내리면 대기 시간이 길어집니다.

**요청이 있을 때만 필요한 모델을 기동하고, 유휴 상태가 이어지면 내리는** 방식으로 해결했습니다.

- 작업이 큐에 들어오면 해당 모델만 기동
- 일정 시간 사용이 없으면 자동 종료
- 다른 연구원이 GPU를 예약하면 진행 중 작업이 끝난 뒤 모델을 내리고, 새 작업은 **실패시키지 않고 큐에 쌓아** 둡니다
- 관리자 화면에서 GPU 상태와 사용자 활동 로그 확인

---

## 🛠 기술 스택

| 계층 | 기술 |
|---|---|
| **Backend** | FastAPI · SQLAlchemy (async) · Pydantic · Alembic |
| **DB** | PostgreSQL (asyncpg) |
| **모델** | MinerU (PDF 추출) · Gemma4 12B (문맥) · TranslateGemma 12B (번역) — **전부 로컬 GPU** |
| **Frontend** | React · TypeScript · Vite |
| **인프라** | Docker Compose · NAS 배포 · SSH 터널로 GPU 서버 연결 |

**API 엔드포인트 44개** — 인증 · 프로젝트 · 문서 · 추출 · 번역 · 작업 · 감사 · 시스템

---

## 📁 프로젝트 구조

```
.
├─ backend/app/
│  ├─ api/                        # FastAPI 라우터
│  │   ├─ auth.py                 #   인증 · 세션
│  │   ├─ projects.py             #   프로젝트
│  │   ├─ documents.py            #   문서 업로드 · 조회
│  │   ├─ extraction.py           #   PDF 추출 · 검수
│  │   ├─ translations.py         #   번역 · 블록 정렬
│  │   ├─ jobs.py                 #   작업 큐 · 재시도
│  │   ├─ audit.py                #   감사 로그 조회
│  │   └─ system.py               #   GPU 상태
│  ├─ services/
│  │   ├─ mineru_client.py        # ① PDF 블록 추출
│  │   ├─ context_client.py       # ② 문맥 생성 · 자료 유형 분류
│  │   ├─ translation_client.py   # ③ 번역
│  │   ├─ translation_windows.py  # 보호 토큰 대조 · 길이비 검증
│  │   ├─ section_contexts.py     # 섹션 분할 · 언어 판별
│  │   ├─ audit_logging.py        # 감사 기록 (노출 필드 제한)
│  │   └─ gpu_manager_client.py   # GPU 온디맨드 기동 연동
│  ├─ models/                     # ORM (문서 · 블록 · 리비전 · 감사)
│  ├─ workers/                    # 백그라운드 작업 실행기
│  └─ core/config.py              # 설정 (모든 시크릿은 환경변수 필수)
│
├─ frontend/src/
│  ├─ AuthScreen.tsx              # 로그인
│  ├─ ProjectsScreen.tsx          # 프로젝트 목록
│  ├─ FilesScreen.tsx             # 문서 업로드 · 목록
│  ├─ DocumentWorkspace.tsx       # 원문/번역 대조 검수
│  ├─ AuditScreen.tsx             # 감사 로그
│  └─ UserManagementScreen.tsx    # 사용자 관리
│
├─ deploy/
│  ├─ docker/                     # 백엔드 · 프런트 · 터널 이미지
│  ├─ local/                      # 로컬 개발용 Compose
│  └─ nas/                        # 배포용 Compose
│
└─ backend/alembic/versions/      # 스키마 마이그레이션
```

---

## 🚀 로컬 실행

### 사전 요구사항

| 항목 | 버전 |
|---|---|
| Python | 3.12 이상 |
| Node.js | 20 이상 |
| PostgreSQL | 16 (Docker로 기동) |

모델 서버(MinerU · Gemma4 · TranslateGemma)는 별도 GPU 환경에서 실행하며, 로컬에서는 해당 엔드포인트만 설정합니다.

### 1. 환경변수

```bash
cp .env.example .env
```

`.env`의 `replace_with_...` 값을 전부 실제 값으로 바꿉니다.

```ini
POSTGRES_PASSWORD=...          # 로컬 DB 비밀번호
SESSION_SECRET=...             # 32자 이상 랜덤 문자열
REGISTRATION_INVITE_CODE=...   # 가입 초대 코드
GOOGLE_CLIENT_ID=...           # (선택) Google 로그인
MINERU_API_URL=...             # 모델 서버 엔드포인트
TRANSLATION_API_URL=...
CONTEXT_API_URL=...
```

> ⚠️ `.env`는 `.gitignore`에 포함돼 있습니다. 실제 값은 절대 커밋하지 마세요.

### 2. DB 기동 및 마이그레이션

```bash
docker compose -f deploy/local/compose.yaml up -d
uv run alembic upgrade head
```

### 3. 관리자 계정 생성

```bash
uv run python -m backend.app.bootstrap_admin
```

### 4. 백엔드 · 프런트엔드 실행

```bash
uv run uvicorn backend.app.main:app --reload
```

```bash
cd frontend && npm install && npm run dev
```

| 대상 | 주소 |
|---|---|
| 프런트엔드 | http://localhost:5173 |
| API 문서 | http://localhost:8000/docs |

---

## 📌 공개 범위

이 저장소는 **시스템 구조와 구현 방식**을 공개합니다. 다음은 포함되어 있지 않습니다.

- 연구에 사용한 판결문 원문과 번역 산출물
- 실제 배포 환경의 접속 정보 및 자격증명
- GPU 서버 운영 스크립트

`.env.example`과 `deploy/nas/env.example`의 값은 전부 플레이스홀더입니다.

---

## ⚖️ 라이선스

연구 목적으로 개발된 프로젝트입니다. 사용된 오픈소스 모델과 라이브러리는 각자의 라이선스를 따릅니다.
