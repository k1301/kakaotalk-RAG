# semantic-cache

`semantic-cache`는 웰체크/일만사 관련 문서와 카카오톡 상담 이력을 기반으로, 질문 유형에 따라 다른 답변 소스를 우선 적용하는 RAG + cache 데모 프로젝트입니다.

핵심 목표는 다음과 같습니다.

- 정책형 질문은 `policy` 규칙과 정책 문서를 우선 사용
- 코드형 질문은 `code` 규칙과 코드 문서를 우선 사용
- 일반 사용법/절차 질문은 `general` 문서 RAG를 사용
- 개인정보/개별 환자 질문은 사람 대응으로 분기

## 현재 구조 요약

질문이 들어오면 앱은 먼저 질문을 분류합니다.

- `policy`
- `code`
- `general`
- `handoff`

이후 흐름은 아래와 같습니다.

1. `policy` / `code`
   - FAQ(rule set) 우선
   - 없으면 같은 `doc_class` 문서만 제한 검색
   - 그래도 불확실하면 추측하지 않음
2. `general`
   - 문서 RAG 우선
   - semantic cache 적극 사용
3. `handoff`
   - 사람 확인 문구 반환

## 주요 파일

- [app.py](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/app.py)
  - Streamlit 앱
  - 질문 분기
  - FAQ 우선 답변
  - `doc_class` filter 기반 RAG
  - 캐시 처리

- [rag_pdf_prep.py](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/rag_pdf_prep.py)
  - PDF 정제
  - 문서 유형 추론
  - 문서 성격별 청킹
  - metadata sidecar 생성

- [upload_prepped_docs_to_kb.py](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/upload_prepped_docs_to_kb.py)
  - 정제 산출물을 Knowledge Base 업로드용으로 반영

- [faq](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/faq)
  - `policy` / `code` 규칙형 FAQ 데이터

## 문서와 데이터 기준

### 원천 데이터

- [파일명수정자료](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/파일명수정자료)
  - 고객이 제공한 PDF 원본
- [엠서클_질의자료](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/엠서클_질의자료)
  - 카카오톡 상담 이력 및 관련 자료

### 현재 분류 기준

- `policy`: 정책/기준/필수 여부/가능 여부
- `code`: AX/F030 같은 코드 및 청구 기준
- `general`: 메뉴 위치, 절차, 사용법, 기능 설명

자세한 기준은 아래 문서를 봅니다.

- [DOC_CLASS_CRITERIA.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/DOC_CLASS_CRITERIA.md)
- [DATA_AND_KB_STRUCTURE.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/DATA_AND_KB_STRUCTURE.md)

## 문서 정제와 청킹

문서 정제 파이프라인은 PDF를 텍스트로 바꾸는 것에 그치지 않고,

- 파일명 메타데이터 파싱
- 본문 preview 기반 문서 성격 보정
- 문서 성격별 청킹 전략 선택
- `doc_class` metadata 부여

까지 포함합니다.

현재 청킹 전략은 크게 아래 기준을 사용합니다.

- `section`
- `page`
- `form`
- `table`
- `qa_pair`

상세 흐름은 아래 문서를 봅니다.

- [DOCUMENT_PREP_PIPELINE.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/DOCUMENT_PREP_PIPELINE.md)
- [RAG_PREP_README.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/RAG_PREP_README.md)
- [RAG_PDF_PREP_FUNCTION_SUMMARY.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/RAG_PDF_PREP_FUNCTION_SUMMARY.md)

## FAQ 운영 방식

FAQ는 질문을 무한정 추가하는 방식이 아니라, **규칙(rule) 단위**로 관리합니다.

즉,

- `질문 1개 = FAQ 1개`

가 아니라,

- `주상병 조건`
- `비대면 F030 불가`
- `교육 필수`
- `AX004/AX005 차이`

처럼 **하나의 규칙**을 두고, 여기에 `keywords`와 `variants`를 붙이는 방식입니다.

이렇게 하면 새 질문이 들어와도 rule을 계속 늘리는 대신,

- 기존 rule에 표현을 추가하거나
- 정말 새로운 정책/코드일 때만 새 rule을 추가

하면 됩니다.

운영 기준은 아래 문서를 참고합니다.

- [FAQ_RULESET_GUIDE.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/FAQ_RULESET_GUIDE.md)

## Knowledge Base 전략

현재 방향은 `KB를 여러 개로 분리`하기보다,

- KB는 하나 유지
- 청크별 `doc_class` metadata 부여
- 앱에서 질문 분기 후 `doc_class` filter 검색

으로 가는 구조입니다.

즉:

- `policy` 질문 -> `doc_class=policy`
- `code` 질문 -> `doc_class=code`
- `general` 질문 -> `doc_class=general`

이 방식으로 검색 대상을 좁힙니다.

## 현재 참고 문서

- [CUSTOMER_DEMO_GUIDE.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/CUSTOMER_DEMO_GUIDE.md)
- [KAKAO_CHAT_TEST_SET.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/KAKAO_CHAT_TEST_SET.md)

## 정리 원칙

- 루트에는 현재 운영/인계에 필요한 문서만 둡니다
- 이전 테스트 산출물과 탐색 문서는 [old](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/old) 아래에 보관합니다

## 다음으로 보면 좋은 문서

처음 보는 경우 아래 순서로 읽는 것을 권장합니다.

1. [DOC_CLASS_CRITERIA.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/DOC_CLASS_CRITERIA.md)
2. [DATA_AND_KB_STRUCTURE.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/DATA_AND_KB_STRUCTURE.md)
3. [FAQ_RULESET_GUIDE.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/FAQ_RULESET_GUIDE.md)
4. [DOCUMENT_PREP_PIPELINE.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/DOCUMENT_PREP_PIPELINE.md)
5. [RAG_PREP_README.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/RAG_PREP_README.md)
6. [app.py](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/app.py)
