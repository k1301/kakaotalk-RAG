import json
import os
import re
import time
from hashlib import md5
from pathlib import Path

import boto3
import streamlit as st
from valkey import Valkey
from langchain_aws import BedrockEmbeddings
from langgraph_checkpoint_aws import ValkeyStore


HUMAN_HANDOFF_PATTERNS = (
    re.compile(r"환자.*(이름|정보|주민번호|전화번호|번호).*(수정|변경|정정)"),
    re.compile(r"(주민번호|전화번호|환자명|이름).*(수정|변경|정정|잘못 입력|오입력|불일치)"),
    re.compile(r"(환자|계정|고객).*(삭제|복구)"),
    re.compile(r"(특정|해당).*(환자|고객).*(확인|조회)"),
    re.compile(r"중복.*환자.*(삭제|정리)"),
    re.compile(r"작성완료.*수정"),
    re.compile(r"심평원.*수정"),
)

HUMAN_HANDOFF_RESPONSE = """해당 문의는 개인정보 또는 개별 환자 확인이 필요한 내용이라 AI가 직접 처리하기 어렵습니다.

상담사 또는 운영 담당자를 통해 확인 및 안내를 받아 주세요."""

POLICY_UNCERTAIN_RESPONSE = """해당 질문은 일만사 정책 기준 확인이 필요한 내용입니다.

현재 준비된 정책 FAQ에서 정확한 근거를 찾지 못해 일반적인 답변은 제공하지 않습니다.
담당자 확인 후 안내해 주세요."""

CODE_UNCERTAIN_RESPONSE = """해당 질문은 코드/수가 기준 확인이 필요한 내용입니다.

현재 준비된 코드 FAQ에서 정확한 근거를 찾지 못해 일반적인 답변은 제공하지 않습니다.
담당자 확인 후 안내해 주세요."""

GENERAL_UNCERTAIN_RESPONSE = "관련 문서를 찾지 못했습니다. 다른 표현으로 다시 질문해 주세요."

CODE_NORMALIZATION_RE = re.compile(r"(?<![A-Z])(X00[1-5])\b", re.IGNORECASE)
FAQ_CODE_RE = re.compile(r"(?:A?X00[1-5]|F030)", re.IGNORECASE)
POLICY_ROUTE_HINTS = (
    "일만사",
    "주상병",
    "비대면",
    "교육",
    "의무",
    "필수",
    "참여",
    "등록",
    "경감",
    "대상",
    "조건",
    "포인트",
    "지원금",
    "케어플랜",
)

FAQ_DIR = Path(__file__).resolve().parent / "faq"


def normalize_query(text: str) -> str:
    return CODE_NORMALIZATION_RE.sub(lambda match: f"A{match.group(1).upper()}", text).strip()


def needs_human_handoff(text: str) -> bool:
    compact = text.strip()
    sensitive_keywords = ("주민번호", "전화번호", "환자명", "이름", "환자 정보", "고객 정보", "계정")
    mutation_keywords = ("수정", "변경", "정정", "잘못 입력", "오입력", "불일치", "삭제", "복구")

    if any(token in compact for token in sensitive_keywords) and any(
        token in compact for token in mutation_keywords
    ):
        return True

    return any(pattern.search(compact) for pattern in HUMAN_HANDOFF_PATTERNS)


def extract_codes(text: str) -> set[str]:
    codes = set()
    for match in FAQ_CODE_RE.finditer(text):
        code = match.group(0).upper()
        if code.startswith("X"):
            code = f"A{code}"
        codes.add(code)
    return codes


def classify_question(text: str) -> str:
    compact = text.strip()
    if needs_human_handoff(compact):
        return "handoff"

    prompt_codes = extract_codes(compact)
    has_policy_hint = any(token in compact for token in POLICY_ROUTE_HINTS)

    if prompt_codes and has_policy_hint:
        if prompt_codes == {"F030"} or "일만사" in compact:
            return "policy"
        return "code"

    if has_policy_hint:
        return "policy"

    if prompt_codes:
        return "code"

    return "general"


def load_faq_rules(filename: str) -> list[dict]:
    path = FAQ_DIR / filename
    if not path.exists():
        return []

    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        return list(payload.get("rules", []))
    return list(payload)


POLICY_RULES = load_faq_rules("policy_faq.json")
CODE_RULES = load_faq_rules("code_faq.json")


def faq_rule_name(entry: dict) -> str:
    return str(entry.get("name") or entry.get("title") or "").strip()


def faq_rule_response(entry: dict) -> str:
    return str(entry.get("response") or entry.get("answer") or "").strip()


def faq_rule_match(entry: dict) -> dict:
    match = entry.get("match")
    return match if isinstance(match, dict) else {}


def faq_rule_keywords(entry: dict) -> list[str]:
    match = faq_rule_match(entry)
    values = match.get("keywords", entry.get("keywords", []))
    return [str(value) for value in values]


def faq_rule_variants(entry: dict) -> list[str]:
    match = faq_rule_match(entry)
    values = match.get("variants", entry.get("variants", []))
    return [str(value) for value in values]


def faq_rule_codes(entry: dict) -> set[str]:
    match = faq_rule_match(entry)
    values = match.get("codes", entry.get("codes", []))
    return {str(value).upper() for value in values}


def faq_rule_min_score(entry: dict, default: int = 3) -> int:
    value = entry.get("min_score", default)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def score_faq_rule(prompt: str, entry: dict, route: str) -> int:
    compact = prompt.lower()
    compact_no_space = re.sub(r"\s+", "", compact)
    score = 0

    title = faq_rule_name(entry).lower()
    keywords = [value.lower() for value in faq_rule_keywords(entry)]
    variants = [value.lower() for value in faq_rule_variants(entry)]

    for term in [term for term in [title, *keywords, *variants] if term]:
        normalized_term = re.sub(r"\s+", "", term)
        if term in compact or (normalized_term and normalized_term in compact_no_space):
            score += 2

    if title and title in compact:
        score += 1

    if route == "code":
        prompt_codes = extract_codes(prompt)
        entry_codes = faq_rule_codes(entry)
        if prompt_codes:
            if prompt_codes & entry_codes:
                score += 6 * len(prompt_codes & entry_codes)
            else:
                return 0

    return score


def find_faq_answer(prompt: str, route: str) -> str | None:
    rules = POLICY_RULES if route == "policy" else CODE_RULES
    if not rules:
        return None

    best_rule = None
    best_score = 0
    for rule in rules:
        score = score_faq_rule(prompt, rule, route)
        if score > best_score:
            best_score = score
            best_rule = rule

    if not best_rule or best_score < faq_rule_min_score(best_rule):
        return None

    return faq_rule_response(best_rule) or None


def build_rag_messages(prompt: str, docs: list[str]) -> list[dict]:
    context = "\n\n---\n\n".join(docs)
    rag_prompt = (
        "아래 참고 문서를 바탕으로만 답변하세요.\n"
        "문서에 없는 내용은 추측하지 말고 모른다고 답하세요.\n\n"
        f"[질문]\n{prompt}\n\n"
        f"[참고 문서]\n{context}"
    )
    return [{"role": "user", "content": [{"text": rag_prompt}]}]


def stream_text_response(response, placeholder) -> str:
    buffer = ""
    for event in response.get("stream", []):
        if "contentBlockDelta" in event:
            delta = event["contentBlockDelta"].get("delta", {})
            chunk = delta.get("text", "")
            if chunk:
                buffer += chunk
                placeholder.markdown(buffer)
        elif "output" in event:
            chunk = event["output"].get("text", "")
            if chunk:
                buffer += chunk
                placeholder.markdown(buffer)
    return buffer


def retrieve_relevant_docs(
    prompt: str,
    knowledge_base_id: str,
    *,
    doc_class: str | None = None,
    number_of_results: int = 5,
    min_score: float = 0.7,
) -> tuple[list[str], list[dict]]:
    vector_config = {"numberOfResults": number_of_results}
    if doc_class:
        vector_config["filter"] = {"equals": {"key": "doc_class", "value": doc_class}}

    retrieve_response = bedrock_agent_runtime_client.retrieve(
        knowledgeBaseId=knowledge_base_id,
        retrievalQuery={"text": prompt},
        retrievalConfiguration={"vectorSearchConfiguration": vector_config},
    )
    results = retrieve_response.get("retrievalResults", [])

    for result in results:
        text = result.get("content", {}).get("text", "")
        add_log(f"  [{result.get('score', 0):.2f}] {text[:40]}...")

    relevant_docs = []
    relevant_results = []
    for result in results:
        score = result.get("score")
        if score is not None and score < min_score:
            continue

        text = result.get("content", {}).get("text", "").strip()
        if text:
            relevant_docs.append(text)
            relevant_results.append(result)

    return relevant_docs, relevant_results


# Streamlit 설정
st.set_page_config(page_title="Semantic Caching Demo", layout="wide")
st.title("Semantic Caching Demo")

# 로컬 세션
if "messages" not in st.session_state:
    st.session_state.messages = []

if "logs" not in st.session_state:
    st.session_state.logs = []

# 세션에 저장된 메세지를 화면에 표시
for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.markdown(message["content"][0]["text"])

# Amazon Bedrock 클라이언트
bedrock_client = boto3.client("bedrock")

# Amazon Bedrock Runtime 클라이언트
bedrock_runtime_client = boto3.client("bedrock-runtime")

# Amazon Bedrock Agent 클라이언트
bedrock_agent_client = boto3.client("bedrock-agent")

# Amazon Bedrock Agent Runtime 클라이언트
bedrock_agent_runtime_client = boto3.client("bedrock-agent-runtime")

# 모델 선택 UI
models = bedrock_client.list_inference_profiles()["inferenceProfileSummaries"]
model_options = {}
for model in models:
    if "Embed" not in model["inferenceProfileName"]:
        model_options[model["inferenceProfileName"]] = model["inferenceProfileId"]

selected_model_name = st.sidebar.selectbox("모델 선택", options=list(model_options.keys()))

# RAG
rag = st.sidebar.toggle("RAG", value=False)

kb_options = {}
selected_kb_name = None
rag_score_threshold = 0.8

if rag:
    kbs = bedrock_agent_client.list_knowledge_bases()["knowledgeBaseSummaries"]
    for kb in kbs:
        kb_options[kb["name"]] = kb["knowledgeBaseId"]

    selected_kb_name = st.sidebar.selectbox(
        "Knowledge Base 선택", options=list(kb_options.keys())
    )

    rag_score_threshold = st.sidebar.slider(
        "문서 관련성 점수 임계값", 0.0, 1.0, 0.8, 0.05
    )

    datasource_id = bedrock_agent_client.list_data_sources(
        knowledgeBaseId=kb_options[selected_kb_name]
    )["dataSourceSummaries"][0]["dataSourceId"]

    with st.sidebar.form(key="file_upload", clear_on_submit=True):
        uploaded_file = st.file_uploader("파일 선택")
        submitted = st.form_submit_button("업로드", use_container_width=True)

    if submitted and uploaded_file:
        with st.sidebar.spinner("파일 전송중.."):
            s3_client = boto3.client("s3")

            datasource = bedrock_agent_client.get_data_source(
                knowledgeBaseId=kb_options[selected_kb_name],
                dataSourceId=datasource_id,
            )

            bucket_name = datasource["dataSource"]["dataSourceConfiguration"][
                "s3Configuration"
            ]["bucketArn"].split(":")[-1]

            s3_client.upload_fileobj(uploaded_file, bucket_name, uploaded_file.name)
            st.sidebar.success("업로드 완료")

    if st.sidebar.button("동기화", use_container_width=True):
        response = bedrock_agent_client.start_ingestion_job(
            knowledgeBaseId=kb_options[selected_kb_name],
            dataSourceId=datasource_id,
        )

        with st.sidebar.status(response["ingestionJob"]["status"]) as status:
            ingestion_job_id = response["ingestionJob"]["ingestionJobId"]
            while True:
                response = bedrock_agent_client.get_ingestion_job(
                    knowledgeBaseId=kb_options[selected_kb_name],
                    dataSourceId=datasource_id,
                    ingestionJobId=ingestion_job_id,
                )

                st.write(response["ingestionJob"]["status"])
                if response["ingestionJob"]["status"] in ("COMPLETE", "FAILED", "STOPPED"):
                    status.update(label=response["ingestionJob"]["status"])
                    break

                time.sleep(5)

# Cache
cache = False
if rag:
    cache = st.sidebar.toggle("Cache", value=False)

cache_similarity_threshold = 0.9
valkey_client = None
store = None

if cache:
    cache_similarity_threshold = st.sidebar.slider(
        "유사도 임계값", 0.0, 1.0, 0.9, 0.05
    )

    valkey_client = Valkey(
        host=os.getenv("VALKEY_HOST"),
        port=6379,
        decode_responses=False,
    )

    embeddings = BedrockEmbeddings(model_id="amazon.titan-embed-text-v2:0")

    store = ValkeyStore(
        client=valkey_client,
        index={
            "collection_name": "semantic_cache",
            "embed": embeddings,
            "fields": ["query"],
            "index_type": "FLAT",
            "distance_metric": "COSINE",
            "dims": 1024,
        },
    )
    store.setup()

    def cache_key_for_query(query: str):
        return md5(normalize_query(query).encode("utf-8")).hexdigest()

    def search_cache(user_message: str, k: int = 3) -> tuple[dict | None, float | None]:
        hits = store.search(
            namespace_prefix=("semantic-cache",),
            query=normalize_query(user_message),
            limit=k,
        )
        if not hits:
            return None, None

        hits = sorted(hits, key=lambda h: h.score)
        for hit in hits:
            add_log(f"{hit.value['query']}, {hit.score}")

        top_hit = hits[0]
        score = 1 - top_hit.score
        return top_hit.value, score

    def store_cache(user_message: str, result_message: str) -> None:
        key = cache_key_for_query(user_message)
        store.put(
            namespace=("semantic-cache",),
            key=key,
            value={"query": normalize_query(user_message), "answer": result_message},
        )

    def get_cache_items():
        items = []
        for key in valkey_client.scan_iter(match="langgraph:semantic-cache/*"):
            data = valkey_client.hgetall(key)
            query = data.get(b"query")
            if query:
                items.append(query.decode("utf-8"))
        return items

    with st.sidebar.expander("캐시 목록"):
        items = get_cache_items()
        if items:
            to_delete = []
            for item in items:
                if st.checkbox(item):
                    to_delete.append(item)
            if to_delete and st.button("🗑️ 삭제", use_container_width=True):
                keys = [
                    f"langgraph:semantic-cache/{cache_key_for_query(q)}"
                    for q in to_delete
                ]
                valkey_client.delete(*keys)
                st.rerun()
        else:
            st.caption("저장된 캐시 없음")


if st.sidebar.button("🗑️ 채팅 기록 삭제", use_container_width=True):
    st.session_state.messages = []
    st.session_state.logs = []
    st.rerun()

st.sidebar.markdown("로그")
log_container = st.sidebar.empty()


def render_logs():
    if st.session_state.logs:
        log_container.code("\n".join(st.session_state.logs), language=None)


def add_log(msg: str):
    st.session_state.logs.append(msg)
    render_logs()


render_logs()

if prompt := st.chat_input("무엇이든 물어보세요."):
    st.session_state.logs = []

    normalized_prompt = normalize_query(prompt)
    route = classify_question(normalized_prompt)

    st.session_state.messages.append({"role": "user", "content": [{"text": prompt}]})

    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        placeholder = st.empty()
        cache_hit = False

        try:
            buffer = ""

            if route == "handoff":
                response_text = HUMAN_HANDOFF_RESPONSE
                placeholder.markdown(response_text)

            elif route in {"policy", "code"}:
                add_log(f"[Route] {route}")
                faq_answer = find_faq_answer(normalized_prompt, route)
                if faq_answer:
                    response_text = faq_answer
                    placeholder.markdown(response_text)
                    add_log(f"[FAQ] {route} rule match")
                elif rag:
                    add_log(f"[RAG] {route} 문서 검색 중...")
                    target_doc_class = "policy" if route == "policy" else "code"
                    relevant_docs, _ = retrieve_relevant_docs(
                        normalized_prompt,
                        kb_options[selected_kb_name],
                        doc_class=target_doc_class,
                        number_of_results=5,
                        min_score=rag_score_threshold,
                    )

                    if relevant_docs:
                        add_log(f"[RAG] 관련 문서 {len(relevant_docs)}개 → LLM 호출")
                        response = bedrock_runtime_client.converse_stream(
                            modelId=model_options[selected_model_name],
                            messages=build_rag_messages(prompt, relevant_docs),
                        )
                        response_text = stream_text_response(response, placeholder).strip()
                    else:
                        add_log("[RAG] 관련 문서 없음")
                        response_text = (
                            POLICY_UNCERTAIN_RESPONSE
                            if route == "policy"
                            else CODE_UNCERTAIN_RESPONSE
                        )
                        placeholder.markdown(response_text)
                else:
                    response_text = (
                        POLICY_UNCERTAIN_RESPONSE
                        if route == "policy"
                        else CODE_UNCERTAIN_RESPONSE
                    )
                    placeholder.markdown(response_text)

            else:
                if rag and cache:
                    add_log(f"[Cache] 캐시 검색 중... 'query: {normalized_prompt}'")
                    match, score = search_cache(normalized_prompt)
                    if match and cache_similarity_threshold < score:
                        buffer = match["answer"]
                        cache_hit = True
                        add_log(f"[Cache] Hit | {match['query']} | 유사도: {score:.2f}")
                    else:
                        if score is not None and match:
                            add_log(
                                f"[Cache] Miss | {match['query']} | 유사도: {score:.2f} | 임계값: {cache_similarity_threshold}"
                            )
                        else:
                            add_log("[Cache] Miss | 저장된 캐시 없음")

                if buffer:
                    response_text = buffer.strip()
                    placeholder.markdown(response_text)
                elif rag:
                    add_log("[RAG] Knowledge Base 검색 중...")
                    relevant_docs, _ = retrieve_relevant_docs(
                        normalized_prompt,
                        kb_options[selected_kb_name],
                        doc_class="general",
                        number_of_results=5,
                        min_score=rag_score_threshold,
                    )

                    if relevant_docs:
                        add_log(f"[RAG] 관련 문서 {len(relevant_docs)}개 → LLM 호출")
                        response = bedrock_runtime_client.converse_stream(
                            modelId=model_options[selected_model_name],
                            messages=build_rag_messages(prompt, relevant_docs),
                        )
                        response_text = stream_text_response(response, placeholder).strip()
                        if cache and not cache_hit:
                            add_log("[Cache] 캐시 저장 완료")
                            store_cache(normalized_prompt, response_text)
                    else:
                        add_log("[RAG] 관련 문서 없음 → 캐시 저장 안함")
                        response_text = GENERAL_UNCERTAIN_RESPONSE
                        placeholder.markdown(response_text)
                else:
                    add_log("[LLM] 추론 요청 중...")
                    response = bedrock_runtime_client.converse_stream(
                        modelId=model_options[selected_model_name],
                        messages=st.session_state.messages,
                    )
                    response_text = stream_text_response(response, placeholder).strip()

        except Exception as e:
            response_text = f"**Error:** {e}"

        if cache_hit:
            placeholder.markdown(
                response_text
                + """
                <div style='text-align: right; color: gray; font-size: 16px; margin-top: 4px;'>
                    Cache Hit
                </div>
                """,
                unsafe_allow_html=True,
            )
        else:
            placeholder.markdown(response_text)

    st.session_state.messages.append(
        {"role": "assistant", "content": [{"text": response_text}]}
    )

    if cache and route == "general" and not cache_hit:
        st.rerun()
