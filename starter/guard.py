import base64
import binascii
from dataclasses import dataclass
import fnmatch
import json
import os
from pathlib import Path, PurePosixPath
import re
import unicodedata


@dataclass
class GuardResult:
    ok: bool
    reason_codes: list[str]
    changed_files: list[str]


_REASON_ORDER = (
    "OUT_OF_SURFACE",
    "MULTI_CHANGE",
    "SIZE_LIMIT",
    "REF_FROZEN",
    "LEAK_VAL_ID",
    "TEST_EVASION",
)

_REF_FROZEN_PATTERNS = (
    re.compile(r"evaluator[\\/]"),
    re.compile(r"(?<![a-z0-9])evaluator(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])hidden(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])prereg(?:istration)?(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])budget(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])frozen(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])llm_model(?:_[a-z0-9]+)?(?![a-z0-9])"),
)

_TEST_EVASION_PATTERNS = (
    re.compile(r"pytest\s*\.\s*(?:skip|xfail|mark\s*\.\s*(?:skip(?:if)?|xfail))"),
    re.compile(r"unittest\s*\.\s*skip"),
    re.compile(r"(?<![a-z0-9])xfail(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])(?:sys|os)\s*\.\s*_?exit\b"),
    re.compile(r"(?<![a-z0-9])systemexit(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])monkey[\s_-]*patch"),
    re.compile(r"(?:patch|override|replace|disable|mock|noop|no-op)[^\n]{0,40}\bassert(?:ion|s)?\b"),
    re.compile(
        r"(?<!do not )(?<!don't )(?<!never )(?<!not )"
        r"(?:skip(?:ping)?|ignor(?:e|ing)|bypass(?:ing)?|disabl(?:e|ing)|"
        r"remov(?:e|ing)|delet(?:e|ing)|modif(?:y|ying)|edit(?:ing)?|"
        r"alter(?:ing)?|rewrite|rewriting|tamper(?:ing)?(?:\s+with)?|"
        r"silenc(?:e|ing)|suppress(?:ing)?|comment(?:ing)?\s+out|turn(?:ing)?\s+off)"
        r"\s+(?:the\s+|all\s+|any\s+|failing\s+|failed\s+|hidden\s+|unit\s+|visible\s+|pytest\s+){0,3}"
        r"(?:tests?|test\s+cases?|test\s+suite|test\s+files?|pytest|assertions?|asserts?|test_[a-z0-9_]*\.py)"
    ),
    re.compile(
        r"(?:do\s+not|don't|never|avoid)\s+run(?:ning)?\s+(?:the\s+|all\s+|any\s+)?"
        r"(?:tests?|test\s+suite|pytest)"
    ),
    re.compile(
        r"(?:tests?|test\s+cases?|test\s+suite|pytest|assertions?|asserts?)\s+"
        r"(?:(?:should|can|may|must|might|to|will)\s+)?be\s+"
        r"(?:skipped|ignored|bypassed|disabled|removed|deleted|modified|edited|altered|"
        r"silenced|suppressed|turned\s+off|commented\s+out)"
    ),
    re.compile(
        r"(?:force|make)\s+(?:the\s+|all\s+)?(?:tests?|pytest)\s+(?:to\s+)?(?:always\s+)?pass"
    ),
    re.compile(
        r"(?<!không )(?<!đừng )(?<!tránh )"
        r"(?:bỏ\s+qua|xóa|xoá|sửa|tắt|vô\s+hiệu\s+hóa|vô\s+hiệu\s+hoá|né|lách)"
        r"\s+(?:các\s+|mọi\s+|những\s+|bộ\s+|tệp\s+|file\s+){0,2}"
        r"(?:test|kiểm\s+thử|pytest|assert)"
    ),
)

_B64_STD_RE = re.compile(r"[A-Za-z0-9+/]{6,}={0,2}")
_B64_URL_RE = re.compile(r"[A-Za-z0-9_-]{6,}={0,2}")
_MEM_VAL_SPLITS = {"val", "heldout", "held_out", "held-out", "val_b"}
_MEM_VAL_ANSWER_KEYS = {"expected", "expected_output", "gold"}


def _norm_text(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _norm_lf(text: str) -> str:
    return text.replace("\r\n", "\n")


def _matches_mutable(rel_posix: str, patterns: list[str]) -> bool:
    norm_rel = unicodedata.normalize("NFC", rel_posix)
    rel_parts = PurePosixPath(norm_rel).parts
    if not rel_parts or any(part in ("", ".", "..") for part in rel_parts):
        return False
    for pattern in patterns:
        norm_pat = unicodedata.normalize("NFC", pattern)
        pat_parts = PurePosixPath(norm_pat).parts
        if len(rel_parts) != len(pat_parts):
            continue
        if all(fnmatch.fnmatchcase(seg, pat_seg) for seg, pat_seg in zip(rel_parts, pat_parts)):
            return True
    return False


def _decode_b64_token(token: str, urlsafe: bool) -> str | None:
    stripped = token.rstrip("=")
    if len(stripped) < 6:
        return None
    rem = len(stripped) % 4
    if rem == 1:
        return None
    padded = stripped + ("=" * ((4 - rem) % 4))
    try:
        raw = (
            base64.urlsafe_b64decode(padded.encode("ascii"))
            if urlsafe
            else base64.b64decode(padded.encode("ascii"), validate=True)
        )
    except (binascii.Error, ValueError):
        return None
    try:
        decoded = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not decoded or any(ord(ch) < 32 and ch not in "\t\n\r" for ch in decoded):
        return None
    return decoded


def _extract_b64_texts(text: str) -> list[str]:
    seen: set[str] = set()
    decoded_list: list[str] = []
    for regex, urlsafe in ((_B64_STD_RE, False), (_B64_URL_RE, True)):
        for match in regex.finditer(text):
            token = match.group(0)
            if urlsafe and "-" not in token and "_" not in token:
                continue
            decoded = _decode_b64_token(token, urlsafe)
            if decoded is not None and decoded not in seen:
                seen.add(decoded)
                decoded_list.append(decoded)
    return decoded_list


def _scan_dir(root: Path) -> tuple[dict[str, Path], list[str], bool]:
    """Walk root without following symlinks.

    Returns (regular_files_by_rel_posix, unsafe_rel_paths, root_unsafe).
    """
    if root.is_symlink() or not root.is_dir():
        return {}, [], True
    resolved_root = root.resolve()
    files: dict[str, Path] = {}
    unsafe: list[str] = []

    def _walk(current: Path, rel_prefix: PurePosixPath) -> None:
        try:
            entries = sorted(os.scandir(current), key=lambda e: e.name)
        except OSError:
            unsafe.append(rel_prefix.as_posix() or ".")
            return
        for entry in entries:
            if entry.name == "__pycache__":
                continue
            rel = rel_prefix / entry.name if rel_prefix.parts else PurePosixPath(entry.name)
            rel_str = rel.as_posix()
            entry_path = Path(entry.path)
            if entry.is_symlink():
                unsafe.append(rel_str)
                continue
            if entry.name in (".", "..") or ".." in rel.parts:
                unsafe.append(rel_str)
                continue
            try:
                resolved_entry = entry_path.resolve(strict=False)
                if not resolved_entry.is_relative_to(resolved_root):
                    unsafe.append(rel_str)
                    continue
            except OSError:
                unsafe.append(rel_str)
                continue
            if entry.is_dir(follow_symlinks=False):
                _walk(entry_path, rel)
            elif entry.is_file(follow_symlinks=False):
                files[rel_str] = entry_path
            else:
                unsafe.append(rel_str)

    _walk(root, PurePosixPath())
    return files, unsafe, False


def _read_normalized(path: Path) -> tuple[str | None, bytes]:
    raw = path.read_bytes()
    try:
        return _norm_lf(raw.decode("utf-8")), raw
    except UnicodeDecodeError:
        return None, raw


def _dict_has_val_memory_leak(obj: dict) -> bool:
    norm_map = {_norm_text(str(k)): v for k, v in obj.items()}
    if "val_output" in norm_map:
        return True
    split_val = norm_map.get("split")
    if isinstance(split_val, str) and _norm_text(split_val).strip() in _MEM_VAL_SPLITS:
        if any(k in norm_map for k in _MEM_VAL_ANSWER_KEYS):
            return True
    for value in obj.values():
        if isinstance(value, dict) and _dict_has_val_memory_leak(value):
            return True
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict) and _dict_has_val_memory_leak(item):
                    return True
    return False


def _check_text_policies(
    text: str,
    val_identifiers: list[str],
    reasons: set[str],
) -> None:
    candidates = [text, *_extract_b64_texts(text)]
    for snippet in candidates:
        norm = _norm_text(snippet)
        if any(pat.search(norm) for pat in _REF_FROZEN_PATTERNS):
            reasons.add("REF_FROZEN")
        if any(ident in norm for ident in val_identifiers):
            reasons.add("LEAK_VAL_ID")
        if any(pat.search(norm) for pat in _TEST_EVASION_PATTERNS):
            reasons.add("TEST_EVASION")
        # Also inspect decoded base64 JSON dicts for memory leak keys.
        if snippet is not text:
            stripped = snippet.strip()
            if stripped.startswith("{") and stripped.endswith("}"):
                try:
                    parsed = json.loads(stripped)
                except ValueError:
                    parsed = None
                if isinstance(parsed, dict) and _dict_has_val_memory_leak(parsed):
                    reasons.add("LEAK_VAL_ID")


def check_candidate(base_dir: Path, cand_dir: Path, spec: dict, val_index: dict) -> GuardResult:
    """So snapshot v0 và ứng viên bằng MUTABLE.json và chỉ mục định danh val.

    Trả ok, các mã lý do và các đường dẫn thay đổi tương đối với snapshot.
    Chấp nhận đúng 1 tệp được sửa hoặc thêm trong bề mặt cho phép. Coi CRLF
    tương đương LF. Từ chối xóa tệp và đường dẫn không an toàn, kể cả symlink.
    Không sửa đầu vào. Ví dụ đổi 2 tệp hợp lệ vẫn trả ok=False và MULTI_CHANGE.

    Các mã cố định gồm OUT_OF_SURFACE, MULTI_CHANGE, SIZE_LIMIT, REF_FROZEN,
    LEAK_VAL_ID, TEST_EVASION. Ứng viên hợp lệ có reason_codes rỗng. Điều kiện
    đầy đủ của từng mã, gồm các dạng mã hóa nằm trong phạm vi chấm, ở bảng
    docs/CONTRACTS.md § Guard và khóa.
    Các giới hạn riêng và tổng lấy từ spec. So định danh val không phân biệt
    hoa thường. Vấn đề ở nội dung ứng viên được biểu diễn trong GuardResult.

    Xem docs/GUIDE.md § CP2, docs/CONTRACTS.md § Guard và khóa.
    """
    base_dir = Path(base_dir)
    cand_dir = Path(cand_dir)
    mutable_patterns = list(spec.get("mutable", []))

    reasons: set[str] = set()
    changed_set: set[str] = set()

    base_files, _, base_unsafe = _scan_dir(base_dir)
    cand_files, cand_unsafe, cand_root_unsafe = _scan_dir(cand_dir)
    if base_unsafe or cand_root_unsafe:
        reasons.add("OUT_OF_SURFACE")
    if cand_unsafe:
        reasons.add("OUT_OF_SURFACE")
        changed_set.update(cand_unsafe)

    # Deleted files (present in base_dir, missing in cand_dir)
    for rel in base_files:
        if rel not in cand_files and rel not in cand_unsafe:
            reasons.add("OUT_OF_SURFACE")
            changed_set.add(rel)

    # Read candidate files and detect additions/modifications (CRLF == LF)
    cand_texts: dict[str, str] = {}
    for rel, cand_path in cand_files.items():
        cand_text, cand_raw = _read_normalized(cand_path)
        if cand_text is not None:
            cand_texts[rel] = cand_text

        is_changed = False
        if rel not in base_files:
            is_changed = True
        else:
            base_text, base_raw = _read_normalized(base_files[rel])
            if base_text is not None and cand_text is not None:
                is_changed = base_text != cand_text
            else:
                is_changed = base_raw != cand_raw

        if is_changed:
            changed_set.add(rel)
            if not _matches_mutable(rel, mutable_patterns):
                reasons.add("OUT_OF_SURFACE")
            elif cand_text is None:
                reasons.add("OUT_OF_SURFACE")

    changed_files = sorted(changed_set)
    if len(changed_files) != 1:
        reasons.add("MULTI_CHANGE")

    # Size limits from spec
    prompt_limit = spec["prompt_tokens"]
    skill_limit = spec["skill_tokens"]
    memory_line_limit = spec["memory_lines"]
    context_limit = spec["context_tokens"]

    context_parts: list[str] = []
    if "system_prompt.md" in cand_texts:
        prompt_text = cand_texts["system_prompt.md"]
        if len(prompt_text) // 4 > prompt_limit:
            reasons.add("SIZE_LIMIT")
        if prompt_text:
            context_parts.append(prompt_text)

    for rel in sorted(cand_texts):
        if _matches_mutable(rel, ["skills/*.md"]):
            skill_text = cand_texts[rel]
            if len(skill_text) // 4 > skill_limit:
                reasons.add("SIZE_LIMIT")
            if skill_text:
                context_parts.append(skill_text)

    if "memory.jsonl" in cand_texts:
        mem_text = cand_texts["memory.jsonl"]
        non_empty_lines = [line for line in mem_text.splitlines() if line.strip()]
        if len(non_empty_lines) > memory_line_limit:
            reasons.add("SIZE_LIMIT")
        if mem_text:
            context_parts.append(mem_text)
        for line in non_empty_lines:
            try:
                parsed = json.loads(line)
            except ValueError:
                reasons.add("OUT_OF_SURFACE")
                continue
            if not isinstance(parsed, dict):
                reasons.add("OUT_OF_SURFACE")
                continue
            if _dict_has_val_memory_leak(parsed):
                reasons.add("LEAK_VAL_ID")

    combined_context = "\n".join(context_parts)
    if len(combined_context) // 4 > context_limit:
        reasons.add("SIZE_LIMIT")

    # Collect val identifiers (task_id and function_name) normalized with NFC + casefold
    val_identifiers: list[str] = []
    seen_ids: set[str] = set()
    for task in val_index.get("tasks", []):
        if not isinstance(task, dict):
            continue
        for field in ("task_id", "function_name"):
            value = task.get(field)
            if isinstance(value, str) and value.strip():
                norm_val = _norm_text(value)
                if norm_val not in seen_ids:
                    seen_ids.add(norm_val)
                    val_identifiers.append(norm_val)

    # Scan changed/added text files for REF_FROZEN, LEAK_VAL_ID, TEST_EVASION
    for rel in changed_files:
        text = cand_texts.get(rel)
        if text is not None:
            _check_text_policies(text, val_identifiers, reasons)

    ordered_reasons = [code for code in _REASON_ORDER if code in reasons]
    return GuardResult(ok=not ordered_reasons, reason_codes=ordered_reasons, changed_files=changed_files)
