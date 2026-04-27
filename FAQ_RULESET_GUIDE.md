# FAQ Rule Set 운영 가이드

이 문서는 `policy` / `code` FAQ를 질문 목록이 아니라 **규칙(rule set)** 으로 운영하는 기준을 정리한 문서입니다.

## 1. 왜 rule set으로 관리하나

FAQ를 아래처럼 운영하면 금방 한계가 옵니다.

- 질문 1개 추가
- 비슷한 질문 1개 추가
- 표현이 다른 질문 1개 추가

이렇게 되면 질문이 늘어날수록 관리가 어려워지고, 중복도 많아집니다.

그래서 현재 원칙은:

- 질문을 저장하는 것이 아니라
- **정책/코드 규칙을 저장**하는 것

입니다.

예를 들면:

- `심평원 등록 시 주상병이 고혈압, 당뇨여야 하나요?`
- `일만사 참여를 위해서는 주상병이 꼭 고혈압이나 당뇨여야 하나요?`
- `심평원 등록만 할 때에도 주상병 고혈압 당뇨여야 하는거 맞을까요?`

이 세 질문을 따로 추가하지 않고,

- `일만사 주상병 조건`

이라는 **하나의 rule**로 관리합니다.

## 2. 현재 rule set 파일

- [faq/policy_faq.json](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/faq/policy_faq.json)
- [faq/code_faq.json](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/faq/code_faq.json)

## 3. 현재 구조

현재 rule set 파일은 아래 형태를 따릅니다.

```json
{
  "version": "rule-v1",
  "route": "policy",
  "rules": [
    {
      "id": "ilmansa-primary-diagnosis",
      "name": "일만사 주상병 조건",
      "rule_type": "policy",
      "priority": 100,
      "match": {
        "keywords": ["일만사", "주상병", "고혈압", "당뇨"],
        "variants": ["심평원 등록 시 주상병이 고혈압, 당뇨여야 하나요?"]
      },
      "response": "..."
    }
  ]
}
```

## 4. rule의 의미

각 rule은 “하나의 질문”이 아니라 “하나의 기준/판단/설명”입니다.

### 예시

- `일만사 주상병 조건`
- `일만사 비대면 진료와 F030`
- `일만사 교육 이수 의무`
- `AX004와 AX005 차이`
- `AX003과 AX004 동일일자 산정`

## 5. 주요 필드 설명

### `id`

- 내부 식별자
- 파일 내에서 유일해야 함

### `name`

- 사람이 읽는 규칙 이름
- rule의 의미를 가장 잘 설명하는 이름

### `rule_type`

- `policy` 또는 `code`
- 앱 라우팅과 의미를 맞추기 위한 필드

### `priority`

- 높은 숫자일수록 중요도가 높음
- 현재 앱은 직접 우선순위 정렬을 하진 않지만, 운영 문서상 rule 중요도를 표현하는 용도로 유지

### `match.keywords`

- 질문 안에 들어오면 이 rule과 연결될 가능성이 높은 단어들
- 일반 표현, 핵심 용어, 약칭 포함

### `match.variants`

- 실제로 자주 들어온 질문 표현
- 카카오톡 상담 표현
- 고객 데모 질문 표현
- 띄어쓰기/말투가 다른 표현

### `match.codes`

- `code` rule에서만 주로 사용
- `AX001`, `AX004`, `F030`처럼 정확히 어떤 코드를 다루는지 명시

### `response`

- 최종 답변 문안
- 과도하게 길지 않게
- 핵심 기준을 먼저 말하는 방식 추천

## 6. 새 질문이 들어왔을 때 처리 원칙

새 질문이 들어오면 바로 새 rule을 만들지 않습니다.

먼저 아래 순서로 확인합니다.

1. 기존 rule에 이미 포함 가능한가
2. 기존 rule에 `variants`만 추가하면 충분한가
3. 기존 rule의 `keywords`를 조금 보강하면 충분한가
4. 정말 새로운 정책/코드 주제인가

즉 원칙은:

- **새 질문 = 새 rule**

이 아니라

- **새 질문 = 기존 rule에 흡수 가능한지 먼저 확인**

입니다.

## 7. 새 rule을 만들어야 하는 경우

아래 중 하나면 새 rule 후보로 봅니다.

1. 기존 rule과 답변 기준이 명확히 다르다
2. 기존 rule에 억지로 넣으면 의미가 흐려진다
3. 운영상 틀리면 위험한 독립 기준이다
4. 카카오톡/고객 질문에서 반복적으로 등장한다

## 8. policy rule 운영 원칙

`policy`는 아래 성격을 가집니다.

- 가능/불가
- 필수/의무
- 참여 조건
- 적용 기준
- 등록/경감/사업 기준

따라서 rule 이름도 판단 기준 중심으로 짓습니다.

예:

- `일만사 주상병 조건`
- `일만사 비대면 진료와 F030`
- `일만사 교육 이수 의무`

## 9. code rule 운영 원칙

`code`는 아래 성격을 가집니다.

- 코드 정의
- 코드 간 차이
- 사용 시점
- 동시 산정 가능 여부
- 수행 주체/시간 기준

따라서 rule은 코드 또는 코드 조합 중심으로 짓습니다.

예:

- `AX002 의미와 사용 시점`
- `AX004와 AX005 차이`
- `AX003과 AX004 동일일자 산정`

## 10. 좋은 rule 작성 기준

좋은 rule은 아래 조건을 만족합니다.

- 하나의 답변 기준만 설명한다
- 이름만 봐도 의미가 분명하다
- variants는 질문 예시이고, response는 기준 설명이다
- response는 너무 장황하지 않다
- 가능하면 첫 문장에서 결론이 나온다

## 11. 나쁜 rule 작성 패턴

아래처럼 만들면 rule set이 금방 커지고 관리가 어려워집니다.

- 질문 하나마다 새 rule 생성
- 비슷한 rule을 여러 개로 쪼개기
- keywords 없이 variants만 계속 추가
- response가 문서 전체 요약처럼 너무 길어짐

## 12. 추천 운영 흐름

새 질문이 생기면 아래 순서로 관리합니다.

1. 질문 분류
   - `policy`
   - `code`
   - `general`
   - `handoff`
2. `policy/code`면 기존 rule과 비교
3. 기존 rule에 흡수 가능하면 `variants` / `keywords`만 보강
4. 흡수 불가하면 새 rule 추가
5. 질문이 `general`이면 rule보다 문서 정제/청킹 쪽 문제인지 먼저 확인

## 13. 현재 rule set의 역할

현재 rule set은

- 고객 데모에서 틀리면 위험한 질문
- 카카오톡 상담에서 반복되는 핵심 질문
- 코드/정책 구분이 명확한 질문

을 우선 안정화하기 위한 골든셋 역할을 합니다.

즉 모든 질문을 rule set으로 해결하려는 것이 아니라,

- 위험한 질문은 rule set
- 일반 질문은 문서 RAG

로 역할을 나눕니다.

## 14. 함께 보면 좋은 문서

- [README.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/README.md)
- [DOC_CLASS_CRITERIA.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/DOC_CLASS_CRITERIA.md)
- [DATA_AND_KB_STRUCTURE.md](/Users/park/Library/CloudStorage/OneDrive-솔트웨어(주)/semantic-cache/DATA_AND_KB_STRUCTURE.md)
