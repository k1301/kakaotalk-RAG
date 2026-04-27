# Document Prep Pipeline

`semantic-cache` 프로젝트에서 문서 정제는 임베딩/검색과 분리된 독립 파이프라인으로 운영한다.

대상 입력:
- `파일명수정자료/*.pdf`

기본 출력:
- `rag_prep/manifest.csv`
- `rag_prep/chunks.jsonl`
- `rag_prep/docs/*.txt`
- `rag_prep/summary.json`

## Stage Diagram

```mermaid
flowchart TD
    A[파일명수정자료 PDF] --> B[파일명 파싱 및 메타 추출]
    B --> C[1차 텍스트 추출<br/>PyPDF2 / pypdf / PyMuPDF]
    C --> D[품질 판정<br/>text_chars / chars_per_page]
    D -->|empty_text 또는 저밀도| E[OCR fallback<br/>Textract]
    D -->|충분한 텍스트| F[정규화]
    E --> F
    F --> G[청크 분할]
    G --> H[manifest.csv]
    G --> I[chunks.jsonl]
    G --> J[docs/*.txt]
    H --> K[정제 결과 검수]
    I --> L[기존 KB ingestion / 임베딩]
```

## Project-Specific Flow

### 1. 입력 수집
- 고객 원본은 보존한다.
- 내부 정제 대상은 `파일명수정자료`만 사용한다.

### 2. 파일명 기반 메타데이터 파싱
- 파일명 규칙: `[출처]_[YYYYMMDD]_[제목].pdf`
- 추출 항목:
  - `source`
  - `raw_date`
  - `normalized_date`
  - `title`
  - `doc_type`
  - `version`

### 3. 1차 텍스트 추출
- 우선 PDF 텍스트 레이어를 직접 읽는다.
- 우선순위:
  - `pypdf`
  - `PyPDF2`
  - `PyMuPDF`

### 4. 품질 판정
- `text_chars == 0`: `empty_text`
- `text_chars < min_text_chars`: `low_text`
- `chars_per_page`가 낮으면 OCR 후보로 본다.

이 단계 결과는 `manifest.csv`에 기록한다.

### 5. OCR fallback
- 이미지형 PDF 또는 스캔형 PDF는 Textract로 OCR 한다.
- 현재 스크립트는 S3 staging 후 Textract async OCR을 지원한다.
- OCR은 기본적으로 다음 경우에만 시도한다.
  - `empty_text`
  - `--ocr-low-density-threshold`를 넘지 못한 문서

### 6. 텍스트 정규화
- 줄바꿈 보정
- 반복 헤더/푸터 제거
- 공백 정리
- 문단 재결합

### 7. 청크 분할
- 문단 블록 기준으로 청크를 생성한다.
- 기본값:
  - `chunk_size=1000`
  - `chunk_overlap=120`

### 8. 산출물 생성
- `manifest.csv`
  - 문서별 메타데이터
  - 추출 상태
  - OCR 사용 여부
  - 문자 수 / 페이지당 문자 수
- `chunks.jsonl`
  - 벡터 적재용 청크 데이터
- `docs/*.txt`
  - 문서별 정제 텍스트
- `summary.json`
  - 전체 집계

## Separation of Concerns

문서 정제 파이프라인은 여기까지 책임진다:
- PDF 처리
- OCR
- 정규화
- 청크화
- 품질 리포트

이후 단계는 기존 인프라가 담당한다:
- Bedrock Knowledge Base ingestion
- Titan text embedding
- S3 Vectors 저장
- RAG retrieve / generate

## Recommended Operating Mode

1. `rag_pdf_prep.py`를 `파일명수정자료`에 실행
2. `summary.json`과 `manifest.csv` 확인
3. `empty_text` 또는 `low_text` 문서만 재검토
4. 결과가 괜찮으면 정제 산출물을 ingestion 파이프라인으로 넘김

`summary.json` 주요 키:
- `documents_needing_ocr_review`
- `documents_with_filename_date_issues`
- `documents_flagged_for_ocr`
- `documents_with_ocr_applied`

## Example Commands

기본 실행:

```powershell
python rag_pdf_prep.py `
  --input-dir "C:\Users\박건희\OneDrive - 솔트웨어(주)\semantic-cache\파일명수정자료" `
  --output-dir "C:\Users\박건희\OneDrive - 솔트웨어(주)\semantic-cache\rag_prep"
```

Textract OCR 포함 실행:

```powershell
python rag_pdf_prep.py `
  --input-dir "C:\Users\박건희\OneDrive - 솔트웨어(주)\semantic-cache\파일명수정자료" `
  --output-dir "C:\Users\박건희\OneDrive - 솔트웨어(주)\semantic-cache\rag_prep" `
  --ocr-backend textract `
  --ocr-s3-bucket "<ocr-staging-bucket>" `
  --ocr-s3-prefix "semantic-cache/ocr" `
  --ocr-low-density-threshold 120
```
