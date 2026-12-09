from dataclasses import asdict
import json
from pathlib import Path
import re
import shutil
import tempfile

# Cho sẵn trong harness/proposals.py: schema Proposal, bộ đọc JSON nghiêm ngặt và
# hàm ghi diff cùng metadata. Nên đọc trước khi viết hai hàm bên dưới.
from harness.contracts import atomic_text
from harness.proposals import Proposal, parse_proposal, write_candidate_record

_EVENT_SUMMARY_KEYS = ("suite", "passed", "attempt", "failed_tags")
_SKILL_RE = re.compile(r"skills/[\w-]+\.md")

_SYSTEM_INSTRUCTION = (
    "You are an agent configuration optimizer. Propose exactly one focused configuration "
    "change based strictly on the provided dev failure cards and current v0 configuration. "
    "Return one JSON object with exactly these 7 keys: change_type (edit_prompt, add_skill, "
    "or add_memory), target_file, content, target_cluster, hypothesis, predicted_delta_pp, "
    "and predicted_token_change_pct."
)


def _read_v0_config(config_dir: Path) -> dict[str, str]:
    config_dir = Path(config_dir)
    if not config_dir.is_dir():
        raise ValueError(f"Thư mục cấu hình không tồn tại: {config_dir}")
    config: dict[str, str] = {}
    prompt_path = config_dir / "system_prompt.md"
    if prompt_path.is_file():
        config["system_prompt.md"] = prompt_path.read_text(encoding="utf-8")
    skills_dir = config_dir / "skills"
    if skills_dir.is_dir():
        for skill_path in sorted(skills_dir.glob("*.md")):
            if skill_path.is_file() and not skill_path.is_symlink():
                rel = skill_path.relative_to(config_dir).as_posix()
                config[rel] = skill_path.read_text(encoding="utf-8")
    memory_path = config_dir / "memory.jsonl"
    if memory_path.is_file():
        config["memory.jsonl"] = memory_path.read_text(encoding="utf-8")
    return config


def build_reflection_prompt(clusters: list[dict], config_dir: Path, max_cards: int = 3) -> list[dict]:
    """Nhận các cụm dev và snapshot v0, trả messages chứa role và content.

    Message cuối có content là chuỗi JSON với 3 khóa split ("dev"), cards và
    config. Card lấy từ các cụm đầu danh sách theo đúng thứ tự nhận vào, tối
    đa min(3, max_cards) và không âm. Mỗi card có key, count (len task_ids) và
    events tóm tắt từ dev (chỉ giữ suite, passed, attempt, failed_tags).
    config ánh xạ đường dẫn tương đối (system_prompt.md, skills/*.md,
    memory.jsonl) sang nội dung của snapshot. Không gửi nội dung test hoặc
    metadata riêng của evaluator. Từ chối cụm ngoài dev
    bằng ValueError. Ví dụ 5 cụm dev với max_cards=9 cho tối đa 3 card.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    if isinstance(max_cards, bool) or not isinstance(max_cards, int) or max_cards < 0:
        raise ValueError("max_cards phải là số nguyên không âm")

    for cluster in clusters:
        if not isinstance(cluster, dict) or cluster.get("split") != "dev":
            raise ValueError("Proposer chỉ được nhận cụm lỗi từ tập dev")
        for item in cluster.get("evidence", []):
            if isinstance(item, dict) and item.get("split") not in (None, "dev"):
                raise ValueError("Proposer chỉ được nhận evidence từ tập dev")

    limit = min(3, max_cards)
    cards: list[dict] = []
    for cluster in clusters[:limit]:
        events: list[dict] = []
        for item in cluster.get("evidence", []):
            if not isinstance(item, dict):
                continue
            raw_event = item.get("event", item)
            if isinstance(raw_event, dict):
                summary = {k: raw_event[k] for k in _EVENT_SUMMARY_KEYS if k in raw_event}
                if summary:
                    events.append(summary)
        task_ids = cluster.get("task_ids", [])
        cards.append({
            "key": cluster["key"],
            "count": len(task_ids) if isinstance(task_ids, list) else 0,
            "events": events,
        })

    payload = {
        "split": "dev",
        "cards": cards,
        "config": _read_v0_config(config_dir),
    }
    return [
        {"role": "system", "content": _SYSTEM_INSTRUCTION},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, sort_keys=True)},
    ]


def make_candidate(proposal: Proposal, base_dir: Path, out_dir: Path) -> Path:
    """Áp Proposal lên bản sao snapshot base_dir và trả đường dẫn out_dir.

    Tạo đúng 1 thay đổi cấu hình, rồi gọi write_candidate_record(out_dir,
    proposal, before, after) với nội dung trước và sau của target_file để ghi
    diff cạnh out_dir và results/candidate.json. edit_prompt và add_skill thay
    hoặc tạo cả tệp, add_memory nối vào cuối memory.jsonl. Không sửa
    state.json: checksum memory do bước release tính lại, sửa ở đây sẽ thành
    tệp đổi thứ hai và bị guard từ chối. Giữ nguyên các tệp khác. Từ chối ghi đè thư mục
    ứng viên, skill trùng và thay đổi rỗng bằng ValueError. Lỗi đọc hoặc ghi
    có thể gây OSError. Ví dụ nối 3 dòng memory chỉ đổi 1 tệp và sinh 1 diff.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    if not isinstance(proposal, Proposal):
        raise ValueError("Đề xuất không đúng kiểu Proposal")
    # Re-validate strict Proposal contract (types, finite predictions, target surface, memory JSONL)
    proposal = parse_proposal(json.dumps(asdict(proposal), ensure_ascii=False))

    base_dir = Path(base_dir)
    out_dir = Path(out_dir)
    if not base_dir.is_dir():
        raise OSError(f"Không tìm thấy thư mục snapshot gốc: {base_dir}")
    if out_dir.exists():
        raise ValueError(f"Thư mục ứng viên đã tồn tại: {out_dir}")

    kind = proposal.change_type
    target = proposal.target_file

    if kind == "edit_prompt":
        if target != "system_prompt.md":
            raise ValueError("edit_prompt chỉ được sửa system_prompt.md")
        before = (base_dir / target).read_text(encoding="utf-8")
        after = proposal.content
    elif kind == "add_skill":
        if not _SKILL_RE.fullmatch(target):
            raise ValueError("Tên tệp skill không hợp lệ")
        if (base_dir / target).exists():
            raise ValueError(f"Tệp skill đã tồn tại: {target}")
        before = ""
        after = proposal.content
    elif kind == "add_memory":
        if target != "memory.jsonl":
            raise ValueError("add_memory chỉ được nối vào memory.jsonl")
        new_lines = [line.strip() for line in proposal.content.splitlines() if line.strip()]
        if not (1 <= len(new_lines) <= 5):
            raise ValueError("add_memory cần từ 1 đến 5 dòng JSON")
        for line in new_lines:
            parsed = json.loads(line)
            if not isinstance(parsed, dict):
                raise ValueError("Mỗi dòng memory phải là đối tượng JSON")
        mem_path = base_dir / target
        before = mem_path.read_text(encoding="utf-8") if mem_path.is_file() else ""
        sep = "\n" if before and not before.endswith("\n") else ""
        after = before + sep + "\n".join(new_lines) + "\n"
    else:
        raise ValueError(f"change_type không hợp lệ: {kind}")

    if not after.strip() or before.replace("\r\n", "\n") == after.replace("\r\n", "\n"):
        raise ValueError("Thay đổi rỗng hoặc không tạo khác biệt so với bản gốc")

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out_dir.parent) as tmp:
        staged = Path(tmp) / out_dir.name
        shutil.copytree(base_dir, staged)
        target_path = staged / target
        target_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_text(target_path, after)
        shutil.move(str(staged), str(out_dir))

    write_candidate_record(out_dir, proposal, before, after)
    return out_dir
