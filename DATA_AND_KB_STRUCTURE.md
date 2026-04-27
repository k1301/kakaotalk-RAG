# 데이터 구조와 Knowledge Base 반영 구조

이 문서는 `semantic-cache` 프로젝트에서

- 원천 데이터가 어디에 있는지
- 정제 산출물이 어떻게 만들어지는지
- Knowledge Base(KB)에는 어떤 방식으로 반영되는지
- 앱은 그 결과를 어떻게 사용하는지

를 한 번에 설명하는 문서입니다.

## 1. 전체 개요

현재 구조의 핵심 원칙은 아래와 같습니다.

1. 원본 데이터는 보존한다
2. 문서는 정제와 분류를 거쳐 검색 가능한 산출물로 만든다
3. KB는 가능하면 하나로 유지한다
4. 대신 청크에 `doc_class` metadata를 넣고, 앱에서 필터 검색한다

즉 방향은:

- 여러 KB로 물리적으로 쪼개기보다
- 하나의 KB에 `policy / code / general`을 함께 넣고
- 질문 분기 후 `doc_class` filter로 검색 대상을 좁히는 방식입니다

## 2. 현재 주요 폴더 역할

### 원천 데이터

- [파일명수정자료](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/파일명수정자료)
  - 고객이 제공한 PDF 원본
  - 주로 문서 RAG와 정책/코드 rule 후보의 출발점

- [엠서클_질의자료](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/엠서클_질의자료)
  - 카카오톡 상담 이력과 관련 자료
  - 실제 질문 표현, 반복 문의, FAQ rule 후보의 출발점

### 현재 운영용 코드/데이터

- [app.py](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/app.py)
  - 질문 분기
  - FAQ 우선 답변
  - `doc_class` 기반 KB 검색
  - cache 처리

- [faq](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/faq)
  - `policy` / `code` 규칙형 FAQ

- [rag_pdf_prep.py](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/rag_pdf_prep.py)
  - PDF 정제
  - 문서 분류
  - 청킹
  - metadata 생성

- [upload_prepped_docs_to_kb.py](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/upload_prepped_docs_to_kb.py)
  - 정제 산출물을 KB 반영용 위치로 업로드

### 참고/이전 산출물

- [old](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/old)
  - 이전 테스트 문서/산출물 보관

- [pilot_6docs](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/pilot_6docs)
  - 분류/청킹 실험용 파일

## 3. 정제 후 만들어지는 산출물

문서 정제 후에는 아래와 같은 산출물이 만들어집니다.

### 문서 단위 산출물

- `docs/*.txt`
  - 문서 전체를 정제한 텍스트

- `manifest.csv`
  - 문서별 메타데이터
  - `doc_type`
  - `doc_class`
  - `chunk_strategy`
  - OCR 여부
  - 문자 수 등

- `summary.json`
  - 전체 처리 요약

### 청크 단위 산출물

- `chunks.jsonl`
  - 청크별 정보
  - 문서/페이지/전략 정보 포함

- `chunk-docs/<strategy>/*.txt`
  - 청크 하나 = txt 하나
  - 실제 KB 반영 실험에 사용하기 쉬운 형태

### metadata sidecar

- `*.metadata.json`
  - 각 문서/청크에 대한 metadata sidecar
  - 현재 중요 필드:
    - `doc_class`
    - `doc_type`
    - `source`
    - `source_file`
    - `chunk_strategy`
    - `page_start`
    - `page_end`

## 4. doc_class의 의미

현재 KB 검색에서 가장 중요한 분류는 `doc_class`입니다.

- `policy`
  - 정책/기준 판단용
- `code`
  - AX/F030 같은 코드 구분용
- `general`
  - 메뉴 위치, 절차, 기능 설명용

자세한 기준은 아래 문서를 참고합니다.

- [DOC_CLASS_CRITERIA.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/DOC_CLASS_CRITERIA.md)

## 5. Knowledge Base 반영 방식

현재 권장 구조는 아래와 같습니다.

### 원칙

- KB는 하나 유지
- `policy / code / general`은 metadata로 분리
- 앱에서 질문 분기 후 `doc_class` filter 검색

### 왜 이렇게 하나

장점:

- 운영이 단순함
- KB가 너무 많이 늘어나지 않음
- 앱에서 분기만 잘하면 검색 대상을 좁힐 수 있음

주의:

- metadata 정확도가 중요함
- `doc_class`가 잘못 들어가면 다른 성격의 문서가 섞일 수 있음

## 6. 앱에서 KB를 사용하는 방식

현재 [app.py](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/app.py)는 질문을 분기한 후 아래처럼 동작합니다.

### policy 질문

1. `policy` rule set 확인
2. 없으면 `doc_class=policy` 문서만 검색
3. 그래도 불확실하면 추측하지 않음

### code 질문

1. `code` rule set 확인
2. 없으면 `doc_class=code` 문서만 검색
3. 필요 시 코드 일치 여부를 추가로 확인

### general 질문

1. `doc_class=general` 문서 검색
2. semantic cache 적극 사용
3. 메뉴/절차 질문은 여기서 처리

### handoff 질문

1. 검색하지 않음
2. 사람 확인 문구 반환

## 7. 벡터DB/KB 정리 원칙

현재 구조에서 “벡터DB를 정리한다”는 것은 보통 아래를 의미합니다.

1. 문서 정제 결과를 일관된 구조로 만든다
2. `doc_class` metadata를 정확히 넣는다
3. 실험용 산출물과 운영용 산출물을 구분한다
4. 불필요한 이전 산출물은 `old/`로 보낸다

즉 중요한 것은 “KB를 많이 만드는 것”보다

- **어떤 문서가 어떤 class인지**
- **어떤 질문이 어떤 class를 봐야 하는지**

를 일관되게 유지하는 것입니다.

## 8. 새 문서가 들어왔을 때 흐름

새 PDF가 들어오면 권장 흐름은 아래와 같습니다.

1. 원본을 [파일명수정자료](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/파일명수정자료)에 둔다
2. `rag_pdf_prep.py` 실행
3. `manifest.csv`에서 `doc_type`, `doc_class`, `chunk_strategy` 확인
4. 문제가 없으면 업로드 산출물 생성
5. `upload_prepped_docs_to_kb.py`로 반영

새 카카오톡 자료가 들어오면 권장 흐름은 아래와 같습니다.

1. 원본 보존
2. `clean_kakao_chat_exports.py`로 정제
3. QA pair 추출
4. `policy/code/general` rule 후보로 검토
5. 필요 시 FAQ rule의 `variants` 또는 `keywords` 보강

## 9. 현재 가장 중요한 운영 포인트

1. KB를 많이 나누지 않는다
2. `doc_class` metadata 정확도를 유지한다
3. `policy/code`는 rule set 우선, `general`은 문서 RAG 우선
4. 새 질문이 들어오면 FAQ를 무한히 늘리지 말고, 먼저 기존 rule에 흡수 가능한지 본다

## 10. 함께 보면 좋은 문서

- [README.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/README.md)
- [DOC_CLASS_CRITERIA.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/DOC_CLASS_CRITERIA.md)
- [DOCUMENT_PREP_PIPELINE.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/DOCUMENT_PREP_PIPELINE.md)
