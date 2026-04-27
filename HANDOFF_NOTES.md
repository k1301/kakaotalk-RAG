# Handoff Notes

## 어떤 `app.py`를 드리면 되는가

- 전달용 `app.py`는 [handoff/app.py](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/handoff/app.py) 입니다.
- 이 파일은 `git 원본 app.py`의 UI 흐름을 최대한 유지하면서, 내부에 **질문 분기 로직만 최소로 추가한 버전**입니다.

즉:
- 모델 선택 / KB 선택 / RAG 토글 / Cache 토글 / 업로드 / 동기화 UI는 원본 흐름을 유지
- 내부 로직만 아래처럼 보강
  - `policy / code / general / handoff` 분기
  - `policy/code`는 FAQ(rule) 우선
  - FAQ 미스 시 `doc_class` 기준 filtered RAG
  - `handoff`는 사람 직접 대응

## 같이 전달해야 하는 파일

- [handoff/app.py](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/handoff/app.py)
- [handoff/faq/policy_faq.json](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/handoff/faq/policy_faq.json)
- [handoff/faq/code_faq.json](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/handoff/faq/code_faq.json)

위 3개는 한 묶음입니다.  
`app.py`는 `faq/` 폴더를 읽기 때문에 FAQ 파일도 같이 있어야 합니다.

## 참고 문서

- 구조 설명: [handoff/README.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/handoff/README.md)
- 분류 기준: [handoff/DOC_CLASS_CRITERIA.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/handoff/DOC_CLASS_CRITERIA.md)
- 데이터/KB 구조: [handoff/DATA_AND_KB_STRUCTURE.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/handoff/DATA_AND_KB_STRUCTURE.md)
- FAQ 운영 방식: [handoff/FAQ_RULESET_GUIDE.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/handoff/FAQ_RULESET_GUIDE.md)
- 문서 정제 파이프라인: [handoff/DOCUMENT_PREP_PIPELINE.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/handoff/DOCUMENT_PREP_PIPELINE.md)
- 배치 테스트 평가: [handoff/BATCH_TEST_EVALUATION_20260426.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/handoff/BATCH_TEST_EVALUATION_20260426.md)
- 배치 테스트 원본 결과: [handoff/batch_test_results_20260426.csv](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/handoff/batch_test_results_20260426.csv)

## 코드 전달 시 주의

- 현재 `handoff/app.py`는 **최소 이식 버전**입니다.
- 팀장님 쪽 코드베이스에 반영할 때는 UI를 그대로 유지하고, 내부 로직만 단계적으로 옮기는 방식이 가장 안전합니다.
- `app_1.py`는 참고용 UI/근거 표시 실험 파일이지, 전달용 메인 파일은 아닙니다.
