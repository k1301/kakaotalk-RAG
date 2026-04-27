from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

FILENAME_RE = re.compile(r"^\[(?P<source>[^\]]+)\]_(?P<raw_date>\d{8})_(?P<title>.+)\.pdf$", re.UNICODE)
ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u2060\ufeff]")
MULTISPACE_RE = re.compile(r"[ \t\u00a0]+")
MULTIBLANK_RE = re.compile(r"\n{3,}")
BULLET_RE = re.compile(r"^([-*•●◦▪■□▶▷☞※]|[0-9]+[.)]|[A-Za-z][.)]|[가-힣][.)])\s+")
VERSION_RE = re.compile(r"\b(v(?:er)?\.?\s*\d+(?:\.\d+)*)\b", re.IGNORECASE)
TOC_HINT_RE = re.compile(r"\bcontents?\b", re.IGNORECASE)
SECTION_HEADING_RE = re.compile(
    r"^(?:[IVX]+(?:\.)?|[0-9]+(?:\.[0-9]+)*[.)]?|[가-힣A-Za-z][.)])\s*"
)
FORM_MARKER_RE = re.compile(r"(?:□|○|◯|▢|서명|체크|주민등록번호|전화번호|생년월일|년 월 일)")
CODE_TOKEN_PATTERN = r"(?:AX00[1-5]|F030|AH200|AA250|AA254|JT040|MT002|S012|IB\d{3}|[A-Z]{1,2}\d{3,4})"
CODE_TOKEN_RE = re.compile(rf"\b{CODE_TOKEN_PATTERN}\b", re.IGNORECASE)
DOC_TYPE_SCORE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "code": (
        "ax001",
        "ax002",
        "ax003",
        "ax004",
        "ax005",
        "f030",
        "수가",
        "청구",
        "산정",
        "코드",
        "교육상담",
        "포괄평가",
        "점검평가",
    ),
    "policy": (
        "주상병",
        "대상자",
        "참여",
        "등록",
        "필수",
        "의무",
        "조건",
        "기준",
        "지침",
        "사업",
        "지원금",
        "비대면",
        "건강실천카드",
    ),
    "manual": (
        "메뉴",
        "버튼",
        "클릭",
        "선택",
        "입력",
        "저장",
        "발송",
        "화면",
        "의사 웹",
        "의사웹",
        "웰체크",
    ),
    "qa": (
        "q&a",
        "질문",
        "답변",
        "문의",
    ),
}
DOC_CLASS_BY_TYPE: dict[str, str] = {
    "code": "code",
    "policy": "policy",
    "guideline": "policy",
    "manual": "general",
    "guide": "general",
    "qa": "general",
    "briefing": "general",
    "update": "general",
    "overview": "general",
    "integration": "general",
    "general": "general",
}
DOC_TYPE_CHUNK_STRATEGY: dict[str, str] = {
    "form": "form",
    "code": "table",
    "guideline": "section",
    "manual": "section",
    "guide": "section",
    "policy": "section",
    "briefing": "page",
    "qa": "page",
    "update": "page",
    "overview": "page",
    "integration": "page",
    "emr": "page",
    "sample": "page",
    "general": "page",
}


@dataclass
class PageText:
    page_number: int
    text: str


@dataclass
class OcrSettings:
    backend: str
    s3_bucket: str
    s3_prefix: str
    aws_region: str
    poll_seconds: int
    timeout_seconds: int
    low_density_threshold: float
    keep_ocr_source: bool


@dataclass
class DocumentRecord:
    # 문서별 메타데이터로, manifest/summary 생성과 후속 검토에 사용한다.
    document_id: str
    source_file: str
    source: str
    raw_date: str
    normalized_date: str
    date_valid: bool
    title: str
    clean_title: str
    doc_class: str
    doc_type: str
    chunk_strategy: str
    tags: str
    version: str
    file_size: int
    file_sha256: str
    primary_extraction_backend: str
    ocr_backend: str
    ocr_used: bool
    ocr_candidate: bool
    ocr_reason: str
    extraction_backend: str
    extraction_status: str
    page_count: int
    text_chars: int
    chars_per_page: float
    chunk_count: int
    note: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prepare PDF files for RAG by extracting text, normalizing it, and producing chunks."
    )
    parser.add_argument("--input-dir", required=True, help="Directory containing PDF files.")
    parser.add_argument("--output-dir", required=True, help="Directory to write prepared outputs into.")
    parser.add_argument("--chunk-size", type=int, default=1000, help="Target chunk size in characters.")
    parser.add_argument("--chunk-overlap", type=int, default=120, help="Overlap size in characters.")
    parser.add_argument(
        "--export-chunk-txt",
        action="store_true",
        help="Export each chunk as an individual txt file for chunking experiments.",
    )
    parser.add_argument(
        "--chunk-txt-dirname",
        default="chunk-docs",
        help="Subdirectory name used when exporting chunk-level txt files.",
    )
    parser.add_argument(
        "--min-text-chars",
        type=int,
        default=80,
        help="Mark extraction as low_text when the normalized document is shorter than this value.",
    )
    parser.add_argument(
        "--ocr-backend",
        choices=("none", "auto", "textract"),
        default="auto",
        help="OCR fallback backend. 'auto' uses Textract when OCR settings are present.",
    )
    parser.add_argument(
        "--ocr-s3-bucket",
        default="",
        help="S3 bucket used to stage PDFs for Textract OCR.",
    )
    parser.add_argument(
        "--ocr-s3-prefix",
        default="rag-prep-ocr",
        help="S3 key prefix for staged OCR documents.",
    )
    parser.add_argument(
        "--aws-region",
        default="",
        help="AWS region for Textract and S3. Defaults to AWS_REGION or ap-northeast-2.",
    )
    parser.add_argument(
        "--ocr-poll-seconds",
        type=int,
        default=5,
        help="Polling interval for Textract OCR jobs.",
    )
    parser.add_argument(
        "--ocr-timeout-seconds",
        type=int,
        default=900,
        help="Maximum wait time for a Textract OCR job.",
    )
    parser.add_argument(
        "--ocr-low-density-threshold",
        type=float,
        default=0.0,
        help="Trigger OCR when chars_per_page is below this value. Set 0 to disable low-density fallback.",
    )
    parser.add_argument(
        "--keep-ocr-source",
        action="store_true",
        help="Keep the staged PDF in S3 after Textract OCR completes.",
    )
    return parser.parse_args()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_title(title: str) -> str:
    # 제목 비교와 파일명 생성이 안정적으로 되도록 공백/문자폭을 정리한다.
    cleaned = unicodedata.normalize("NFKC", title).strip()
    cleaned = cleaned.replace("..", ".")
    cleaned = MULTISPACE_RE.sub(" ", cleaned)
    return cleaned.strip(" .")


def normalize_date(raw_date: str) -> tuple[str, bool]:
    # YYYYMMDD 형식 파일명 날짜를 표준 날짜 문자열로 바꾼다.
    try:
        return datetime.strptime(raw_date, "%Y%m%d").date().isoformat(), True
    except ValueError:
        return "", False


def infer_doc_type(title: str) -> tuple[str, list[str]]:
    # 파일명에서 얻은 힌트로 1차 문서 유형을 추론한다.
    # 최종 유형은 본문 preview를 본 뒤 refine_doc_type_with_content()에서 보정한다.
    lowered = title.lower()
    tags: list[str] = []

    def add(tag: str) -> None:
        if tag not in tags:
            tags.append(tag)

    if "지침" in title:
        add("guideline")
    if "서식" in title:
        add("form")
    if "메뉴얼" in title or "매뉴얼" in title:
        add("manual")
    if "가이드" in title:
        add("guide")
    if "하는법" in title or "사용법" in title:
        add("guide")
    if "설명회" in title:
        add("briefing")
    if "q&a" in lowered:
        add("qa")
    if "수가" in title or "청구" in title:
        add("code")
    if "지침" in title or "기준" in title:
        add("policy")
    if "사업설명" in title or "사업 소개" in title:
        add("policy")
    if "업데이트" in title:
        add("update")
    if "사업소개" in title:
        add("overview")
    if "샘플" in title:
        add("sample")
    if "연동" in title:
        add("integration")
    if "emr" in lowered:
        add("emr")

    if not tags:
        tags.append("general")
    return tags[0], tags


def infer_doc_class(doc_type: str, tags: list[str]) -> str:
    # 앱 라우팅과 KB filter용 상위 분류.
    # 세부 유형은 doc_type으로 남기고, 검색은 code/policy/general 축으로 단순화한다.
    if doc_type in DOC_CLASS_BY_TYPE:
        return DOC_CLASS_BY_TYPE[doc_type]
    if "code" in tags and "policy" not in tags and "guideline" not in tags:
        return "code"
    return "general"


def build_doc_type_preview(pages: list[PageText], *, preview_pages: int = 3, preview_chars: int = 5000) -> str:
    # 최종 청킹 전에 앞부분 텍스트만 가볍게 읽어 문서 성격을 추정한다.
    parts: list[str] = []
    total = 0
    for page in pages[:preview_pages]:
        text = page.text.strip()
        if not text:
            continue
        remaining = preview_chars - total
        if remaining <= 0:
            break
        clipped = text[:remaining]
        parts.append(clipped)
        total += len(clipped)
        if total >= preview_chars:
            break
    return "\n".join(parts)


def score_doc_type_hints(title: str, preview_text: str, initial_tags: list[str]) -> tuple[str, list[str], dict[str, int]]:
    # 제목과 본문 앞부분을 함께 보고 code/policy/manual/qa 성격을 점수화한다.
    scores: dict[str, int] = defaultdict(int)
    lowered_title = unicodedata.normalize("NFKC", title).lower()
    lowered_preview = unicodedata.normalize("NFKC", preview_text).lower()

    for tag in initial_tags:
        if tag == "guideline":
            scores["policy"] += 5
        elif tag == "manual":
            scores["manual"] += 5
        elif tag == "guide":
            scores["manual"] += 4
        elif tag == "qa":
            scores["qa"] += 5
        elif tag == "briefing":
            scores["briefing"] += 4
        elif tag == "code":
            scores["code"] += 5
        elif tag == "policy":
            scores["policy"] += 5
        elif tag != "general":
            scores[tag] += 2

    if FORM_MARKER_RE.search(preview_text):
        scores["form"] += 8

    for doc_type, keywords in DOC_TYPE_SCORE_KEYWORDS.items():
        for keyword in keywords:
            title_hits = lowered_title.count(keyword)
            preview_hits = lowered_preview.count(keyword)
            scores[doc_type] += title_hits * 3
            scores[doc_type] += min(preview_hits, 6)

    heading_like_lines = 0
    short_lines = 0
    for raw_line in preview_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if SECTION_HEADING_RE.match(line):
            heading_like_lines += 1
        if len(line) <= 32:
            short_lines += 1

    if heading_like_lines >= 6:
        scores["manual"] += 2
        scores["policy"] += 2
    if short_lines >= 10 and scores["briefing"] > 0:
        scores["briefing"] += 2

    ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    inferred_tags: list[str] = []
    for tag, score in ordered:
        if score <= 0:
            continue
        if tag not in inferred_tags:
            inferred_tags.append(tag)

    top_type = inferred_tags[0] if inferred_tags else "general"
    return top_type, inferred_tags or ["general"], dict(scores)


def refine_doc_type_with_content(title: str, pages: list[PageText], initial_tags: list[str]) -> tuple[str, list[str], str]:
    # 제목 기반 1차 분류를 본문 preview로 보정한다.
    preview_text = build_doc_type_preview(pages)
    refined_type, refined_tags, scores = score_doc_type_hints(title, preview_text, initial_tags)

    merged_tags: list[str] = []
    for tag in initial_tags + refined_tags:
        if tag not in merged_tags:
            merged_tags.append(tag)

    note_parts = [f"{key}={value}" for key, value in sorted(scores.items()) if value > 0]
    return refined_type, merged_tags or ["general"], ", ".join(note_parts)


def infer_version(title: str) -> str:
    # 제목에 포함된 버전 표기(v1, ver 1.2 등)를 별도 메타데이터로 뽑는다.
    match = VERSION_RE.search(title)
    if not match:
        return ""
    return match.group(1).replace(" ", "")


def safe_stem(text: str) -> str:
    value = re.sub(r'[<>:"/\\|?*]', "_", text)
    value = MULTISPACE_RE.sub(" ", value).strip()
    return value[:120] or "document"


def parse_filename(path: Path) -> tuple[str, str, str, str, bool, str]:
    # 파일명 규칙을 기준으로 source/date/title을 분해하고,
    # 규칙이 어긋난 경우에도 최대한 제목은 살려서 처리한다.
    match = FILENAME_RE.match(path.name)
    if not match:
        stem = normalize_title(path.stem)
        return "unknown", "", stem, "", False, "filename_pattern_mismatch"

    source = match.group("source")
    raw_date = match.group("raw_date")
    title = match.group("title")
    normalized, valid = normalize_date(raw_date)
    note = "" if valid else "invalid_date_in_filename"
    return source, raw_date, title, normalized, valid, note


def normalize_repetition_key(line: str) -> str:
    # 숫자 차이만 있는 반복 헤더/푸터도 같은 문자열로 인식할 수 있게 정규화한다.
    value = unicodedata.normalize("NFKC", line)
    value = MULTISPACE_RE.sub(" ", value).strip()
    value = re.sub(r"\d+", "<num>", value)
    return value


def is_page_noise(line: str) -> bool:
    # 페이지 번호처럼 문서 본문과 무관한 짧은 표시를 제거한다.
    if not line:
        return True
    if re.fullmatch(r"-?\s*\d+\s*-?", line):
        return True
    if re.fullmatch(r"\d+\s*/\s*\d+", line):
        return True
    if re.fullmatch(r"page\s+\d+(?:\s+of\s+\d+)?", line, re.IGNORECASE):
        return True
    return False


def collapse_repeated_tokens(text: str, max_repeats: int = 1) -> str:
    # OCR/추출 오류로 같은 토큰이 과하게 반복된 경우를 눌러준다.
    tokens = text.split()
    if not tokens:
        return ""

    cleaned: list[str] = []
    previous_key = ""
    repeat_count = 0
    for token in tokens:
        token_key = re.sub(r"\d+", "<num>", token)
        if token_key == previous_key:
            repeat_count += 1
            if repeat_count > max_repeats:
                continue
        else:
            previous_key = token_key
            repeat_count = 1
        cleaned.append(token)

    return " ".join(cleaned)


def is_toc_noise(text: str) -> bool:
    # 목차성 문단은 검색 품질을 해치는 경우가 많아 별도 노이즈로 취급한다.
    compact = text.strip()
    if not compact:
        return False
    if "목차" in compact or TOC_HINT_RE.search(compact):
        return len(re.findall(r"\d+", compact)) >= 3 or len(compact.split()) <= 40
    return False


def is_repetitive_noise(text: str) -> bool:
    # 특정 단어가 지나치게 많이 반복되면 의미 없는 추출 결과로 본다.
    tokens = text.split()
    if len(tokens) < 6:
        return False

    token_counts = Counter(re.sub(r"\d+", "<num>", token) for token in tokens)
    _, top_count = token_counts.most_common(1)[0]
    return top_count >= 4 and (top_count / len(tokens)) >= 0.5


def clean_paragraph(text: str) -> str:
    # 문단 단위 후처리의 최종 관문으로, 유지할 가치가 있는 문단만 남긴다.
    compact = MULTISPACE_RE.sub(" ", text).strip()
    if not compact:
        return ""
    if is_page_noise(compact):
        return ""
    if is_toc_noise(compact):
        return ""

    compact = collapse_repeated_tokens(compact, max_repeats=1)
    compact = MULTISPACE_RE.sub(" ", compact).strip()
    if not compact:
        return ""
    if re.fullmatch(r"[-–—_=:/\\|,.·()\[\]\s\d]+", compact):
        return ""
    if is_repetitive_noise(compact):
        return ""
    return compact


def should_join_lines(previous: str, current: str) -> bool:
    # PDF 줄바꿈이 의미 없는 경우가 많아서, 문장/불릿 패턴을 보고 이어붙일지 판단한다.
    if not previous or not current:
        return False
    if BULLET_RE.match(current):
        return False
    if current.startswith(("(", "[", "※", "■", "□", "●", "•", "-", "http://", "https://")):
        return False
    if len(current) <= 24 and not current.endswith((".", ":", ";", "?", "!", "다", "요")):
        return False
    if previous.endswith((".", "!", "?", ":", ";", "]", ")", "다.", "요.", "함.")):
        return False
    if previous.endswith(("•", "●", "■", "□", "-", ":", "※")):
        return False
    return True


def collapse_wrapped_lines(lines: list[str]) -> str:
    # 한 문단 안에서 줄마다 끊긴 텍스트를 자연스러운 문장 흐름으로 복원한다.
    if not lines:
        return ""

    merged = [lines[0]]
    for line in lines[1:]:
        if should_join_lines(merged[-1], line):
            merged[-1] = f"{merged[-1]} {line}"
        else:
            merged.append(line)
    return "\n".join(merged)


def collect_noise_keys(raw_pages: list[str]) -> set[str]:
    # 여러 페이지에 반복 등장하는 머리말/꼬리말 후보를 수집한다.
    total_pages = len(raw_pages)
    if total_pages < 3:
        return set()

    counts: Counter[str] = Counter()
    for raw in raw_pages:
        lines = [
            MULTISPACE_RE.sub(" ", unicodedata.normalize("NFKC", line)).strip()
            for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        ]
        lines = [line for line in lines if line]
        candidates = lines[:2] + lines[-2:]
        seen: set[str] = set()
        for candidate in candidates:
            if len(candidate) < 8:
                continue
            key = normalize_repetition_key(candidate)
            if key in seen:
                continue
            seen.add(key)
            counts[key] += 1

    threshold = max(3, int(total_pages * 0.7))
    return {key for key, count in counts.items() if count >= threshold}


def normalize_page(raw_text: str, noise_keys: set[str]) -> str:
    # 한 페이지를 문단 단위 텍스트로 정리한다.
    # 반복 헤더/푸터를 제거하고, 줄바꿈을 다시 묶고, 명확한 노이즈를 걷어낸다.
    normalized = unicodedata.normalize("NFKC", raw_text)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    normalized = ZERO_WIDTH_RE.sub("", normalized)

    kept_lines: list[str] = []
    for raw_line in normalized.split("\n"):
        line = MULTISPACE_RE.sub(" ", raw_line).strip()
        if not line:
            kept_lines.append("")
            continue
        if is_page_noise(line):
            continue
        if normalize_repetition_key(line) in noise_keys:
            continue
        kept_lines.append(line)

    paragraphs: list[str] = []
    seen_paragraphs: set[str] = set()
    current: list[str] = []
    for line in kept_lines:
        if not line:
            if current:
                paragraph = clean_paragraph(collapse_wrapped_lines(current))
                if paragraph:
                    paragraph_key = normalize_repetition_key(paragraph)
                    if paragraph_key not in seen_paragraphs:
                        seen_paragraphs.add(paragraph_key)
                        paragraphs.append(paragraph)
                current = []
            continue
        current.append(line)
    if current:
        paragraph = clean_paragraph(collapse_wrapped_lines(current))
        if paragraph:
            paragraph_key = normalize_repetition_key(paragraph)
            if paragraph_key not in seen_paragraphs:
                seen_paragraphs.add(paragraph_key)
                paragraphs.append(paragraph)

    text = "\n\n".join(part.strip() for part in paragraphs if part.strip())
    text = MULTIBLANK_RE.sub("\n\n", text).strip()
    return text


def normalize_pages(raw_pages: list[str]) -> list[PageText]:
    # 문서 전체에서 반복 노이즈를 먼저 찾고, 그 기준으로 페이지별 정규화를 수행한다.
    noise_keys = collect_noise_keys(raw_pages)
    return [
        PageText(page_number=index, text=normalize_page(raw_text, noise_keys))
        for index, raw_text in enumerate(raw_pages, start=1)
    ]


def classify_extraction(text_chars: int, min_text_chars: int) -> str:
    # 추출 결과를 empty/low/ok로 단순 분류해 후속 OCR 판단과 요약에 사용한다.
    if text_chars == 0:
        return "empty_text"
    if text_chars < min_text_chars:
        return "low_text"
    return "ok"


def summarize_pages(pages: list[PageText], min_text_chars: int) -> tuple[str, int, float, str]:
    # 페이지 목록을 문서 단위 지표로 집계한다.
    full_text = "\n\n".join(page.text for page in pages if page.text).strip()
    text_chars = len(full_text)
    chars_per_page = round((text_chars / len(pages)), 1) if pages else 0.0
    extraction_status = classify_extraction(text_chars, min_text_chars)
    return full_text, text_chars, chars_per_page, extraction_status


def load_extractor() -> tuple[str, Callable[[Path], list[str]]]:
    # 우선 로컬 PDF 텍스트 추출기를 사용하고, OCR은 보조 수단으로만 사용한다.
    try:
        from pypdf import PdfReader

        def extract_with_pypdf(path: Path) -> list[str]:
            reader = PdfReader(str(path))
            return [page.extract_text() or "" for page in reader.pages]

        return "pypdf", extract_with_pypdf
    except ImportError:
        pass

    try:
        from PyPDF2 import PdfReader as PyPdf2Reader

        def extract_with_pypdf2(path: Path) -> list[str]:
            reader = PyPdf2Reader(str(path))
            return [page.extract_text() or "" for page in reader.pages]

        return "PyPDF2", extract_with_pypdf2
    except ImportError:
        pass

    try:
        import fitz

        def extract_with_fitz(path: Path) -> list[str]:
            document = fitz.open(path)
            try:
                return [page.get_text("text") or "" for page in document]
            finally:
                document.close()

        return "PyMuPDF", extract_with_fitz
    except ImportError:
        pass

    raise SystemExit(
        "No PDF extraction backend found. Install one of: pypdf, PyPDF2, or PyMuPDF."
    )


def build_document_id(path: Path, sha256: str) -> str:
    # 동일 제목 문서가 여러 번 들어와도 충돌하지 않도록 파일 해시를 함께 붙인다.
    stem = safe_stem(path.stem)
    return f"{stem}__{sha256[:10]}"


def build_ocr_settings(args: argparse.Namespace) -> OcrSettings:
    # CLI 인자를 OCR 실행에 바로 사용할 설정 객체로 묶는다.
    region = args.aws_region or os.getenv("AWS_REGION", "ap-northeast-2")
    return OcrSettings(
        backend=args.ocr_backend,
        s3_bucket=args.ocr_s3_bucket.strip(),
        s3_prefix=args.ocr_s3_prefix.strip().strip("/"),
        aws_region=region,
        poll_seconds=max(args.ocr_poll_seconds, 1),
        timeout_seconds=max(args.ocr_timeout_seconds, 30),
        low_density_threshold=max(args.ocr_low_density_threshold, 0.0),
        keep_ocr_source=args.keep_ocr_source,
    )


def should_attempt_ocr(text_chars: int, chars_per_page: float, settings: OcrSettings) -> tuple[bool, str]:
    # OCR은 텍스트가 비어 있거나, 문자 밀도가 너무 낮을 때만 후보로 올린다.
    reasons: list[str] = []
    if text_chars == 0:
        reasons.append("empty_text")
    if settings.low_density_threshold > 0 and chars_per_page < settings.low_density_threshold:
        reasons.append(f"low_density<{settings.low_density_threshold:g}")
    return bool(reasons), "|".join(reasons)


def build_ocr_key(path: Path, file_sha: str, settings: OcrSettings) -> str:
    # Textract 임시 업로드 경로는 파일 해시와 랜덤 suffix를 함께 써서 충돌을 피한다.
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", path.name)
    prefix = settings.s3_prefix or "rag-prep-ocr"
    return f"{prefix}/{file_sha[:12]}-{uuid.uuid4().hex[:12]}-{safe_name}"


def wait_for_textract_job(textract_client, job_id: str, settings: OcrSettings) -> None:
    # Textract 비동기 작업이 끝날 때까지 polling 하며 실패/타임아웃을 명시적으로 처리한다.
    start_time = time.monotonic()
    while True:
        response = textract_client.get_document_text_detection(JobId=job_id)
        status = response.get("JobStatus", "")
        if status in {"SUCCEEDED", "PARTIAL_SUCCESS"}:
            return
        if status == "FAILED":
            raise RuntimeError(response.get("StatusMessage", "Textract job failed"))
        if time.monotonic() - start_time > settings.timeout_seconds:
            raise TimeoutError(f"Textract job timed out after {settings.timeout_seconds} seconds")
        time.sleep(settings.poll_seconds)


def collect_textract_pages(textract_client, job_id: str) -> list[str]:
    # Textract 응답의 LINE 블록을 페이지별 텍스트로 다시 조립한다.
    pages: dict[int, list[str]] = defaultdict(list)
    next_token = None
    page_count = 0

    while True:
        params = {"JobId": job_id}
        if next_token:
            params["NextToken"] = next_token
        response = textract_client.get_document_text_detection(**params)
        page_count = max(page_count, int(response.get("DocumentMetadata", {}).get("Pages", 0) or 0))

        for block in response.get("Blocks", []):
            if block.get("BlockType") != "LINE":
                continue
            page_number = int(block.get("Page", 1) or 1)
            text = str(block.get("Text", "")).strip()
            if text:
                pages[page_number].append(text)

        next_token = response.get("NextToken")
        if not next_token:
            break

    if page_count == 0 and pages:
        page_count = max(pages)

    return ["\n".join(pages.get(page_number, [])).strip() for page_number in range(1, page_count + 1)]


def run_textract_ocr(path: Path, file_sha: str, settings: OcrSettings) -> list[str]:
    # Textract는 비동기 작업이므로 PDF를 S3에 올린 뒤 완료를 기다리고,
    # 페이지별 텍스트를 수집한 후 필요 없으면 임시 업로드 파일을 삭제한다.
    if not settings.s3_bucket:
        raise ValueError("ocr_s3_bucket is required for Textract OCR")

    import boto3

    s3_client = boto3.client("s3", region_name=settings.aws_region)
    textract_client = boto3.client("textract", region_name=settings.aws_region)
    object_key = build_ocr_key(path, file_sha, settings)
    s3_client.upload_file(str(path), settings.s3_bucket, object_key)

    try:
        response = textract_client.start_document_text_detection(
            DocumentLocation={"S3Object": {"Bucket": settings.s3_bucket, "Name": object_key}}
        )
        job_id = response["JobId"]
        wait_for_textract_job(textract_client, job_id, settings)
        return collect_textract_pages(textract_client, job_id)
    finally:
        if not settings.keep_ocr_source:
            try:
                s3_client.delete_object(Bucket=settings.s3_bucket, Key=object_key)
            except Exception:
                pass


def split_into_blocks(pages: list[PageText]) -> list[dict[str, object]]:
    # 기존 단순 청킹 방식에서 쓰던 블록 분리 함수다.
    blocks: list[dict[str, object]] = []
    for page in pages:
        if not page.text:
            continue
        for block in page.text.split("\n\n"):
            content = block.strip()
            if not content:
                continue
            blocks.append({"page_number": page.page_number, "text": content})
    return blocks


def split_paragraphs(text: str) -> list[str]:
    # 현재 정규화 결과는 빈 줄 기준 문단 구조를 갖기 때문에 이를 기본 블록으로 쓴다.
    return [paragraph.strip() for paragraph in text.split("\n\n") if paragraph.strip()]


def build_block(page_number: int, text: str, kind: str = "paragraph") -> dict[str, object]:
    # 청킹 전에 공통 블록 포맷으로 맞춰 이후 로직을 단순화한다.
    return {"page_number": page_number, "text": text.strip(), "kind": kind}


def split_long_text(text: str, max_chars: int) -> list[str]:
    # 너무 긴 문단은 보수적으로 잘라서 페이지/섹션 의도를 유지하면서도
    # 과하게 큰 블록이 생기지 않게 한다.
    compact = text.strip()
    if not compact:
        return []
    if len(compact) <= max_chars:
        return [compact]

    separators = (
        r"\n+",
        r"(?<=[.!?])\s+",
        r"(?<=[다요함])\s+",
    )
    for separator in separators:
        units = [unit.strip() for unit in re.split(separator, compact) if unit.strip()]
        if len(units) <= 1:
            continue

        chunks: list[str] = []
        current = ""
        for unit in units:
            if len(unit) > max_chars:
                if current:
                    chunks.append(current.strip())
                    current = ""
                chunks.extend(split_long_text(unit, max_chars))
                continue

            candidate = unit if not current else f"{current} {unit}"
            if len(candidate) <= max_chars:
                current = candidate
            else:
                chunks.append(current.strip())
                current = unit

        if current:
            chunks.append(current.strip())
        if chunks:
            return chunks

    words = compact.split()
    if len(words) > 1:
        chunks = []
        current = ""
        for word in words:
            candidate = word if not current else f"{current} {word}"
            if len(candidate) <= max_chars:
                current = candidate
            else:
                if current:
                    chunks.append(current.strip())
                current = word
        if current:
            chunks.append(current.strip())
        if chunks:
            return chunks

    return [compact[index : index + max_chars].strip() for index in range(0, len(compact), max_chars)]


def is_probable_heading(text: str) -> bool:
    # 지침/매뉴얼에서 제목처럼 보이는 짧은 문장을 찾아 section 경계 후보로 쓴다.
    compact = MULTISPACE_RE.sub(" ", text).strip()
    if not compact or len(compact) > 90:
        return False
    if compact.endswith(":"):
        return True
    if SECTION_HEADING_RE.match(compact):
        return True

    heading_keywords = (
        "목적",
        "개요",
        "배경",
        "방향",
        "절차",
        "기준",
        "안내",
        "준수사항",
        "질의",
        "응답",
        "운영 절차",
        "처방시 확인사항",
        "교육상담",
        "환자관리",
        "점검 및 평가",
        "포괄평가",
    )
    return any(keyword in compact for keyword in heading_keywords) and len(compact.split()) <= 12


def normalize_form_text(text: str) -> str:
    # 체크박스/번호 항목 앞에 줄바꿈을 보강해 서식 필드가 한 덩어리로 뭉개지지 않게 한다.
    normalized = re.sub(r"\s*(□|○|◯|▢)\s*", r"\n\1 ", text)
    normalized = re.sub(r"\s*([0-9]+[.)])\s*", r"\n\1 ", normalized)
    normalized = MULTIBLANK_RE.sub("\n\n", normalized)
    return normalized.strip()


def is_probable_table_header(text: str) -> bool:
    compact = MULTISPACE_RE.sub(" ", text).strip()
    if not compact or len(compact) > 120:
        return False
    header_keywords = (
        "분류번호",
        "코드",
        "분류",
        "점수",
        "항목",
        "제목",
        "세부 인정 사항",
        "연번",
        "질의",
        "답변",
    )
    hits = sum(1 for keyword in header_keywords if keyword in compact)
    return hits >= 2


def split_table_like_paragraph(text: str) -> list[tuple[str, str]]:
    # 코드/질의응답 표가 한 문단으로 풀린 경우를 대비해
    # row 비슷한 단위를 보수적으로 분리한다.
    compact = MULTISPACE_RE.sub(" ", text).strip()
    if not compact:
        return []

    if "연번" in compact and "질" in compact and "답" in compact and "?" in compact:
        header = ""
        body = compact
        header_match = re.match(r"^(.*?연번\s+질\s*의\s+답\s*변)\s+", compact)
        if header_match:
            header = header_match.group(1).strip()
            body = compact[header_match.end() :].strip()

        row_starts: list[int] = []
        for match in re.finditer(r"\b(\d{1,2})\s+(?=[‘\"'(가-힣A-Za-z])", body):
            question_end = body.find("?", match.start(), match.start() + 180)
            if question_end != -1:
                row_starts.append(match.start())

        if row_starts:
            pieces: list[str] = []
            for index, start in enumerate(row_starts):
                end = row_starts[index + 1] if index + 1 < len(row_starts) else len(body)
                piece = body[start:end].strip()
                if piece:
                    pieces.append(piece)

            result: list[tuple[str, str]] = []
            if header:
                result.append(("header", header))
            result.extend(("row", piece) for piece in pieces)
            return result

    if CODE_TOKEN_RE.search(compact):
        pieces = [
            piece.strip(" ,")
            for piece in re.split(rf"(?=\b{CODE_TOKEN_PATTERN}\b)", compact)
            if piece.strip()
        ]
        if len(pieces) > 1:
            result: list[tuple[str, str]] = []
            for index, piece in enumerate(pieces):
                kind = "row" if index > 0 or CODE_TOKEN_RE.match(piece) else "header"
                result.append((kind, piece))
            return result

    return [("paragraph", compact)]


def build_page_blocks(pages: list[PageText], max_block_chars: int = 360) -> list[dict[str, object]]:
    # 슬라이드나 연동 가이드처럼 페이지 단위 의미가 큰 문서는
    # 각 페이지를 비교적 독립적으로 유지하는 편이 유리하다.
    blocks: list[dict[str, object]] = []
    for page in pages:
        for paragraph in split_paragraphs(page.text):
            for piece in split_long_text(paragraph, max_block_chars):
                blocks.append(build_block(page.page_number, piece))
    return blocks


def build_section_blocks(pages: list[PageText], max_block_chars: int = 420) -> list[dict[str, object]]:
    # 매뉴얼/지침류 문서는 제목 경계를 살려서
    # 서로 다른 절차가 한 청크에 뒤섞이지 않도록 한다.
    blocks: list[dict[str, object]] = []
    for page in pages:
        for paragraph in split_paragraphs(page.text):
            pieces = split_long_text(paragraph, max_block_chars)
            for piece in pieces:
                kind = "heading" if is_probable_heading(piece) else "paragraph"
                blocks.append(build_block(page.page_number, piece, kind=kind))
    return blocks


def build_form_blocks(pages: list[PageText], max_block_chars: int = 260) -> list[dict[str, object]]:
    # 서식 문서는 필드 단위로 짧게 자르고 페이지 경계를 유지하는 편이 좋다.
    blocks: list[dict[str, object]] = []
    for page in pages:
        if not page.text:
            continue
        page_text = normalize_form_text(page.text)
        for paragraph in split_paragraphs(page_text):
            kind = "field" if FORM_MARKER_RE.search(paragraph) else "paragraph"
            for piece in split_long_text(paragraph, max_block_chars):
                blocks.append(build_block(page.page_number, piece, kind=kind))
    return blocks


def build_table_blocks(pages: list[PageText], max_block_chars: int = 320) -> list[dict[str, object]]:
    # 코드/수가 문서에서 표 헤더와 행을 최대한 보존해
    # 한 행이 한 청크에 가깝게 남도록 블록을 만든다.
    blocks: list[dict[str, object]] = []
    current_heading = ""
    current_table_header = ""

    for page in pages:
        if not page.text:
            continue

        for paragraph in split_paragraphs(page.text):
            if is_probable_heading(paragraph):
                current_heading = MULTISPACE_RE.sub(" ", paragraph).strip()
                blocks.append(build_block(page.page_number, current_heading, kind="heading"))
                current_table_header = ""
                continue

            for unit_kind, unit_text in split_table_like_paragraph(paragraph):
                unit_text = MULTISPACE_RE.sub(" ", unit_text).strip()
                if not unit_text:
                    continue

                if unit_kind == "header" and is_probable_table_header(unit_text):
                    current_table_header = unit_text
                    for piece in split_long_text(unit_text, max_block_chars):
                        blocks.append(build_block(page.page_number, piece, kind="table_header"))
                    continue

                if unit_kind == "row":
                    row_text = unit_text
                    if current_heading and current_heading not in row_text:
                        row_text = f"{current_heading}\n{row_text}"
                    if current_table_header and current_table_header not in row_text:
                        row_text = f"{current_table_header}\n{row_text}"
                    for piece in split_long_text(row_text, max_block_chars):
                        blocks.append(build_block(page.page_number, piece, kind="row"))
                    continue

                kind = "paragraph"
                for piece in split_long_text(unit_text, max_block_chars):
                    blocks.append(build_block(page.page_number, piece, kind=kind))

    return blocks


def overlap_tail(blocks: list[dict[str, object]], overlap_chars: int) -> list[dict[str, object]]:
    if not blocks:
        return []
    selected: list[dict[str, object]] = []
    total = 0
    for block in reversed(blocks):
        selected.insert(0, block)
        total += len(str(block["text"]))
        if total >= overlap_chars:
            break
    return selected


def render_chunk_text(
    title: str,
    source: str,
    normalized_date: str,
    start_page: int,
    end_page: int,
    body: str,
) -> str:
    del source, normalized_date, start_page, end_page
    clean_title = title.strip()
    clean_body = body.strip()
    if not clean_title:
        return clean_body
    if clean_body.startswith(clean_title):
        return clean_body
    return f"{clean_title}\n\n{clean_body}".strip()


def build_chunks(
    document_id: str,
    title: str,
    source: str,
    normalized_date: str,
    blocks: list[dict[str, object]],
    chunk_size: int,
    chunk_overlap: int,
) -> list[dict[str, object]]:
    chunks: list[dict[str, object]] = []
    current: list[dict[str, object]] = []
    current_len = 0

    for block in blocks:
        block_text = str(block["text"]).strip()
        if not block_text:
            continue
        block_len = len(block_text) + 2
        if current and current_len + block_len > chunk_size:
            start_page = int(current[0]["page_number"])
            end_page = int(current[-1]["page_number"])
            body = "\n\n".join(str(item["text"]) for item in current)
            index = len(chunks) + 1
            chunks.append(
                {
                    "chunk_id": f"{document_id}::chunk-{index:04d}",
                    "document_id": document_id,
                    "chunk_index": index,
                    "page_start": start_page,
                    "page_end": end_page,
                    "text": render_chunk_text(title, source, normalized_date, start_page, end_page, body),
                }
            )
            current = overlap_tail(current, chunk_overlap)
            current_len = sum(len(str(item["text"])) + 2 for item in current)

        current.append(block)
        current_len += block_len

    if current:
        start_page = int(current[0]["page_number"])
        end_page = int(current[-1]["page_number"])
        body = "\n\n".join(str(item["text"]) for item in current)
        index = len(chunks) + 1
        chunks.append(
            {
                "chunk_id": f"{document_id}::chunk-{index:04d}",
                "document_id": document_id,
                "chunk_index": index,
                "page_start": start_page,
                "page_end": end_page,
                "text": render_chunk_text(title, source, normalized_date, start_page, end_page, body),
            }
        )

    return chunks


def pack_blocks_into_chunks(
    document_id: str,
    title: str,
    source: str,
    normalized_date: str,
    blocks: list[dict[str, object]],
    chunk_size: int,
    chunk_overlap: int,
    *,
    flush_on_page_change: bool,
    flush_before_heading: bool,
) -> list[dict[str, object]]:
    # 선택된 전략에 따라 제목 경계나 페이지 경계에서 끊어가며
    # 최종 청크를 조립한다.
    chunks: list[dict[str, object]] = []
    current: list[dict[str, object]] = []
    current_len = 0

    def emit(selected: list[dict[str, object]]) -> None:
        if not selected:
            return
        start_page = int(selected[0]["page_number"])
        end_page = int(selected[-1]["page_number"])
        body = "\n\n".join(str(item["text"]) for item in selected)
        index = len(chunks) + 1
        chunks.append(
            {
                "chunk_id": f"{document_id}::chunk-{index:04d}",
                "document_id": document_id,
                "chunk_index": index,
                "page_start": start_page,
                "page_end": end_page,
                "text": render_chunk_text(title, source, normalized_date, start_page, end_page, body),
            }
        )

    for block in blocks:
        block_text = str(block["text"]).strip()
        if not block_text:
            continue

        if flush_on_page_change and current and block["page_number"] != current[-1]["page_number"]:
            emit(current)
            current = []
            current_len = 0

        if flush_before_heading and block.get("kind") == "heading" and current:
            emit(current)
            current = []
            current_len = 0

        block_len = len(block_text) + 2
        if current and current_len + block_len > chunk_size:
            emit(current)
            if chunk_overlap > 0 and not flush_on_page_change:
                current = overlap_tail(current, chunk_overlap)
                current_len = sum(len(str(item["text"])) + 2 for item in current)
            else:
                current = []
                current_len = 0

        current.append(block)
        current_len += block_len

    if current:
        emit(current)

    return chunks


def select_chunk_strategy(doc_type: str, tags: list[str]) -> str:
    # 복잡한 분류기 없이도 파일명 규칙만으로 청킹 전략이 정해지도록
    # 단순하고 결정적인 규칙으로 유지한다.
    if doc_type in DOC_TYPE_CHUNK_STRATEGY:
        return DOC_TYPE_CHUNK_STRATEGY[doc_type]
    if "code" in tags:
        return "table"
    if any(tag in {"policy", "code"} for tag in tags):
        return "section"
    return "page"


def resolve_document_profile(doc_type: str, tags: list[str]) -> tuple[str, str]:
    # 문서 유형으로부터 앱 라우팅용 상위 class와 청킹 전략을 함께 결정한다.
    doc_class = infer_doc_class(doc_type, tags)
    chunk_strategy = select_chunk_strategy(doc_type, tags)
    return doc_class, chunk_strategy


def build_chunks_by_doc_type(
    document_id: str,
    title: str,
    source: str,
    normalized_date: str,
    doc_type: str,
    tags: list[str],
    pages: list[PageText],
    chunk_size: int,
    chunk_overlap: int,
    strategy: str | None = None,
) -> list[dict[str, object]]:
    # 정규화된 문서를 구조에 맞는 청킹 전략으로 분기한다.
    strategy = strategy or select_chunk_strategy(doc_type, tags)

    if strategy == "form":
        blocks = build_form_blocks(pages, max_block_chars=max(180, min(chunk_size // 2, 260)))
        return pack_blocks_into_chunks(
            document_id=document_id,
            title=title,
            source=source,
            normalized_date=normalized_date,
            blocks=blocks,
            chunk_size=max(260, min(chunk_size, 550)),
            chunk_overlap=min(chunk_overlap, 60),
            flush_on_page_change=True,
            flush_before_heading=False,
        )

    if strategy == "section":
        blocks = build_section_blocks(pages, max_block_chars=max(240, min(chunk_size // 2, 420)))
        return pack_blocks_into_chunks(
            document_id=document_id,
            title=title,
            source=source,
            normalized_date=normalized_date,
            blocks=blocks,
            chunk_size=max(400, min(chunk_size, 850)),
            chunk_overlap=min(chunk_overlap, 140),
            flush_on_page_change=False,
            flush_before_heading=True,
        )

    if strategy == "table":
        blocks = build_table_blocks(pages, max_block_chars=max(220, min(chunk_size // 2, 360)))
        chunks: list[dict[str, object]] = []
        for index, block in enumerate(blocks, start=1):
            block_text = str(block["text"]).strip()
            if not block_text:
                continue
            page_number = int(block["page_number"])
            chunks.append(
                {
                    "chunk_id": f"{document_id}::chunk-{len(chunks)+1:04d}",
                    "document_id": document_id,
                    "chunk_index": len(chunks) + 1,
                    "page_start": page_number,
                    "page_end": page_number,
                    "text": render_chunk_text(title, source, normalized_date, page_number, page_number, block_text),
                }
            )
        return chunks

    blocks = build_page_blocks(pages, max_block_chars=max(220, min(chunk_size // 2, 360)))
    return pack_blocks_into_chunks(
        document_id=document_id,
        title=title,
        source=source,
        normalized_date=normalized_date,
        blocks=blocks,
        chunk_size=max(320, min(chunk_size, 750)),
        chunk_overlap=min(chunk_overlap, 80),
        flush_on_page_change=True,
        flush_before_heading=False,
    )


def write_document_text(path: Path, record: DocumentRecord, text: str) -> None:
    # 현재 업로더가 KB로 올리는 주 산출물은 docs/*.txt 이다.
    clean_title = record.clean_title.strip()
    clean_body = text.strip()

    if clean_title and clean_body and not clean_body.startswith(clean_title):
        rendered = f"{clean_title}\n\n{clean_body}"
    else:
        rendered = clean_body or clean_title

    path.write_text(rendered.strip() + "\n", encoding="utf-8")


def write_metadata_sidecar(path: Path, metadata_attributes: dict[str, object]) -> None:
    # Bedrock Knowledge Base S3 source가 읽는 companion metadata 파일.
    sidecar_path = Path(f"{path}.metadata.json")
    payload = {"metadataAttributes": metadata_attributes}
    sidecar_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_document_metadata(record: DocumentRecord) -> dict[str, object]:
    # 검색 filter와 디버깅에 필요한 핵심 속성만 유지한다.
    return {
        "doc_class": record.doc_class,
        "doc_type": record.doc_type,
        "chunk_strategy": record.chunk_strategy,
        "source": record.source or "unknown",
        "source_file": record.source_file,
        "document_id": record.document_id,
        "normalized_date": record.normalized_date or "",
        "ocr_used": record.ocr_used,
    }


def build_chunk_metadata(record: DocumentRecord, chunk: dict[str, object]) -> dict[str, object]:
    # chunk 단위 filter용 메타데이터.
    return {
        "doc_class": record.doc_class,
        "doc_type": record.doc_type,
        "chunk_strategy": record.chunk_strategy,
        "source": record.source or "unknown",
        "source_file": record.source_file,
        "document_id": record.document_id,
        "chunk_id": chunk["chunk_id"],
        "chunk_index": int(chunk["chunk_index"]),
        "page_start": int(chunk["page_start"]),
        "page_end": int(chunk["page_end"]),
        "normalized_date": record.normalized_date or "",
    }


def render_chunk_document_text(record: DocumentRecord, chunk: dict[str, object]) -> str:
    # chunk별 txt는 비교 실험에서 바로 KB에 올릴 수 있게,
    # 최소한의 메타데이터와 본문을 함께 담는다.
    lines = [
        f"제목: {record.clean_title}",
        f"원본파일: {record.source_file}",
        f"출처: {record.source or 'unknown'}",
        f"문서유형: {record.doc_type}",
        f"청킹전략: {record.chunk_strategy}",
        f"페이지: {chunk['page_start']}-{chunk['page_end']}",
    ]
    if record.normalized_date:
        lines.append(f"문서날짜: {record.normalized_date}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(str(chunk["text"]).strip())
    return "\n".join(lines).strip() + "\n"


def chunk_filename(record: DocumentRecord, chunk: dict[str, object]) -> str:
    # chunk 단위 업로드 시 사람이 봐도 구분 가능하도록 제목과 index를 함께 넣는다.
    title_stem = safe_stem(record.clean_title or record.document_id)
    return f"{title_stem}__chunk-{int(chunk['chunk_index']):04d}.txt"


def write_chunk_texts(
    output_dir: Path, chunks: list[dict[str, object]], records_by_id: dict[str, DocumentRecord]
) -> None:
    # KB가 재청킹하지 않도록 chunk 하나를 파일 하나로 내보낸다.
    for chunk in chunks:
        record = records_by_id[chunk["document_id"]]
        strategy_dir = output_dir / record.chunk_strategy
        strategy_dir.mkdir(parents=True, exist_ok=True)
        rendered = render_chunk_document_text(record, chunk)
        chunk_path = strategy_dir / chunk_filename(record, chunk)
        chunk_path.write_text(rendered, encoding="utf-8")
        write_metadata_sidecar(chunk_path, build_chunk_metadata(record, chunk))


def prepare_pdf(
    path: Path,
    output_dir: Path,
    extractor_name: str,
    extractor: Callable[[Path], list[str]],
    chunk_size: int,
    chunk_overlap: int,
    min_text_chars: int,
    ocr_settings: OcrSettings,
) -> tuple[DocumentRecord, list[dict[str, object]]]:
    # PDF 1건에 대한 전체 준비 흐름:
    # 메타데이터 파싱 -> 텍스트 추출 -> 필요 시 OCR -> 청킹 -> 문서 txt 저장
    source, raw_date, title, normalized_date, date_valid, filename_note = parse_filename(path)
    clean_title = normalize_title(title)
    initial_doc_type, initial_tags = infer_doc_type(clean_title)
    version = infer_version(clean_title)
    file_sha = sha256_file(path)
    document_id = build_document_id(path, file_sha)

    notes: list[str] = [filename_note] if filename_note else []
    raw_pages = extractor(path)
    primary_pages = normalize_pages(raw_pages)
    primary_text, primary_chars, primary_chars_per_page, primary_status = summarize_pages(
        primary_pages, min_text_chars
    )

    final_pages = primary_pages
    extraction_backend = extractor_name
    ocr_backend = ""
    ocr_used = False

    ocr_candidate, ocr_reason = should_attempt_ocr(primary_chars, primary_chars_per_page, ocr_settings)
    if ocr_candidate:
        if ocr_settings.backend == "none":
            notes.append(f"ocr_skipped:{ocr_reason}")
        elif not ocr_settings.s3_bucket:
            notes.append(f"ocr_not_run_missing_s3_bucket:{ocr_reason}")
        else:
            try:
                ocr_raw_pages = run_textract_ocr(path, file_sha, ocr_settings)
                ocr_pages = normalize_pages(ocr_raw_pages)
                ocr_text, ocr_chars, ocr_chars_per_page, _ = summarize_pages(ocr_pages, min_text_chars)
                # OCR 결과가 실제로 더 나을 때만 기본 추출 결과를 대체한다.
                if ocr_chars > primary_chars:
                    final_pages = ocr_pages
                    extraction_backend = f"{extractor_name}+textract"
                    ocr_backend = "textract"
                    ocr_used = True
                    notes.append(
                        f"ocr_applied:{ocr_reason}:chars {primary_chars}->{ocr_chars}; density {primary_chars_per_page}->{ocr_chars_per_page}"
                    )
                elif ocr_text:
                    notes.append(
                        f"ocr_not_better:{ocr_reason}:chars {primary_chars}->{ocr_chars}; density {primary_chars_per_page}->{ocr_chars_per_page}"
                    )
                else:
                    notes.append(f"ocr_no_text:{ocr_reason}")
            except Exception as exc:
                notes.append(f"ocr_failed:{type(exc).__name__}:{str(exc)[:160]}")

    refined_doc_type, refined_tags, doc_type_note = refine_doc_type_with_content(
        clean_title, final_pages, initial_tags
    )
    if refined_doc_type != initial_doc_type:
        notes.append(f"doc_type_refined:{initial_doc_type}->{refined_doc_type}")
    if doc_type_note:
        notes.append(f"doc_type_scores:{doc_type_note}")

    full_text, text_chars, chars_per_page, extraction_status = summarize_pages(final_pages, min_text_chars)
    doc_type = refined_doc_type
    tags = refined_tags
    doc_class, chunk_strategy = resolve_document_profile(doc_type, tags)
    chunks = build_chunks_by_doc_type(
        document_id=document_id,
        title=clean_title,
        source=source,
        normalized_date=normalized_date,
        doc_type=doc_type,
        tags=tags,
        pages=final_pages,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        strategy=chunk_strategy,
    )

    record = DocumentRecord(
        document_id=document_id,
        source_file=path.name,
        source=source,
        raw_date=raw_date,
        normalized_date=normalized_date,
        date_valid=date_valid,
        title=title,
        clean_title=clean_title,
        doc_class=doc_class,
        doc_type=doc_type,
        chunk_strategy=chunk_strategy,
        tags="|".join(tags),
        version=version,
        file_size=path.stat().st_size,
        file_sha256=file_sha,
        primary_extraction_backend=extractor_name,
        ocr_backend=ocr_backend,
        ocr_used=ocr_used,
        ocr_candidate=ocr_candidate,
        ocr_reason=ocr_reason,
        extraction_backend=extraction_backend,
        extraction_status=extraction_status,
        page_count=len(final_pages),
        text_chars=text_chars,
        chars_per_page=chars_per_page,
        chunk_count=len(chunks),
        note=" | ".join(note for note in notes if note),
    )

    docs_dir = output_dir / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    document_path = docs_dir / f"{document_id}.txt"
    write_document_text(document_path, record, full_text)
    write_metadata_sidecar(document_path, build_document_metadata(record))
    return record, chunks


def write_manifest(path: Path, records: list[DocumentRecord]) -> None:
    # manifest는 문서 단위 점검표로, 후속 검토와 디버깅에 사용한다.
    fieldnames = [
        "document_id",
        "source_file",
        "source",
        "raw_date",
        "normalized_date",
        "date_valid",
        "title",
        "clean_title",
        "doc_class",
        "doc_type",
        "chunk_strategy",
        "tags",
        "version",
        "file_size",
        "file_sha256",
        "primary_extraction_backend",
        "ocr_backend",
        "ocr_used",
        "ocr_candidate",
        "ocr_reason",
        "extraction_backend",
        "extraction_status",
        "page_count",
        "text_chars",
        "chars_per_page",
        "chunk_count",
        "note",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for record in records:
            writer.writerow(record.__dict__)


def write_chunks(path: Path, chunks: list[dict[str, object]], records_by_id: dict[str, DocumentRecord]) -> None:
    # chunks.jsonl은 docs/*.txt보다 풍부한 메타데이터를 담고 있어
    # 현재 KB 업로더가 직접 쓰지 않더라도 오프라인 분석에 유용하다.
    with path.open("w", encoding="utf-8") as handle:
        for chunk in chunks:
            record = records_by_id[chunk["document_id"]]
            payload = {
                "chunk_id": chunk["chunk_id"],
                "document_id": chunk["document_id"],
                "chunk_index": chunk["chunk_index"],
                "page_start": chunk["page_start"],
                "page_end": chunk["page_end"],
                "source_file": record.source_file,
                "source": record.source,
                "doc_class": record.doc_class,
                "doc_type": record.doc_type,
                "chunk_strategy": record.chunk_strategy,
                "tags": record.tags.split("|"),
                "raw_date": record.raw_date,
                "normalized_date": record.normalized_date,
                "date_valid": record.date_valid,
                "title": record.clean_title,
                "version": record.version,
                "ocr_used": record.ocr_used,
                "extraction_backend": record.extraction_backend,
                "text": chunk["text"],
            }
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


def write_summary(path: Path, records: list[DocumentRecord], chunk_count: int, ocr_settings: OcrSettings) -> None:
    # summary는 전체 준비 결과 요약과 OCR 검토 대상 문서를 함께 기록한다.
    summary = {
        "document_count": len(records),
        "chunk_count": chunk_count,
        "ocr_backend": ocr_settings.backend,
        "ocr_s3_bucket": ocr_settings.s3_bucket,
        "documents_with_filename_date_issues": [
            record.source_file for record in records if not record.date_valid
        ],
        "documents_needing_ocr_review": [
            record.source_file
            for record in records
            if record.extraction_status in {"low_text", "empty_text"}
        ],
        "documents_flagged_for_ocr": [record.source_file for record in records if record.ocr_candidate],
        "documents_with_ocr_applied": [record.source_file for record in records if record.ocr_used],
        "documents_with_ocr_failures": [
            record.source_file
            for record in records
            if "ocr_failed:" in record.note
        ],
    }
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    # 입력 디렉터리의 PDF를 일괄 처리하고
    # docs/, manifest.csv, chunks.jsonl, summary.json 을 출력한다.
    args = parse_args()
    input_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir)

    if not input_dir.exists():
        raise SystemExit(f"Input directory not found: {input_dir}")

    output_dir.mkdir(parents=True, exist_ok=True)
    extractor_name, extractor = load_extractor()
    ocr_settings = build_ocr_settings(args)

    records: list[DocumentRecord] = []
    chunks: list[dict[str, object]] = []

    pdf_files = sorted(input_dir.glob("*.pdf"))
    if not pdf_files:
        raise SystemExit(f"No PDF files found in: {input_dir}")

    for pdf_path in pdf_files:
        record, doc_chunks = prepare_pdf(
            path=pdf_path,
            output_dir=output_dir,
            extractor_name=extractor_name,
            extractor=extractor,
            chunk_size=args.chunk_size,
            chunk_overlap=args.chunk_overlap,
            min_text_chars=args.min_text_chars,
            ocr_settings=ocr_settings,
        )
        records.append(record)
        chunks.extend(doc_chunks)
        print(
            f"[prepared] {pdf_path.name} | backend={record.extraction_backend} | chars={record.text_chars} | chunks={record.chunk_count}"
        )

    records_by_id = {record.document_id: record for record in records}
    write_manifest(output_dir / "manifest.csv", records)
    write_chunks(output_dir / "chunks.jsonl", chunks, records_by_id)
    if args.export_chunk_txt:
        write_chunk_texts(output_dir / args.chunk_txt_dirname, chunks, records_by_id)
    write_summary(output_dir / "summary.json", records, len(chunks), ocr_settings)

    print(f"[done] documents={len(records)} chunks={len(chunks)} output={output_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
