from dataclasses import dataclass
import json
from pathlib import Path


class SplitError(ValueError):
    pass


@dataclass
class Cluster:
    key: str
    task_ids: list[str]
    evidence: list[dict]
    hypothesis: str = ""
    split: str = "dev"


def load_dev_trace(path: str) -> list[dict]:
    """Đọc tệp UTF-8 JSONL tại path, trả danh sách object theo thứ tự tệp.

    Bỏ dòng trắng, tệp rỗng cho danh sách rỗng. Một dòng thiếu split hoặc
    có split khác dev làm hỏng cả lượt đọc và gây SplitError. Tệp thiếu gây
    OSError, JSON lỗi gây ValueError. Ví dụ 2 dòng dev và 1 dòng trắng cho 2 row.

    Xem docs/GUIDE.md § CP1, docs/CONTRACTS.md § Tác vụ và trace.
    """
    text = Path(path).read_text(encoding="utf-8")
    rows: list[dict] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            raise ValueError("Dòng trace không phải đối tượng JSON")
        if row.get("split") != "dev":
            raise SplitError(f"Trace chứa dữ liệu ngoài tập dev: split={row.get('split')!r}")
        rows.append(row)
    return rows


def _first_failed_tag(row: dict) -> str | None:
    tags = row.get("failed_tags")
    if isinstance(tags, list):
        for tag in tags:
            if isinstance(tag, str) and tag.strip():
                return tag
    events = row.get("events")
    if isinstance(events, list):
        for event in events:
            if isinstance(event, dict) and event.get("type") == "test_result":
                ev_tags = event.get("failed_tags")
                if isinstance(ev_tags, list):
                    for tag in ev_tags:
                        if isinstance(tag, str) and tag.strip():
                            return tag
    return None


def cluster_failures(rows: list[dict], min_size: int = 3) -> list[Cluster]:
    """Nhận trace dev và kích thước cụm tối thiểu, trả các Cluster tất định.

    Cụm dùng khóa family:tag đầu tiên, chỉ gồm tác vụ trượt, tính task_id
    duy nhất. Evidence lưu tối thiểu 2 event test_result thật dưới dạng
    {task_id, split, event}. hypothesis ban đầu rỗng. Loại cụm nhỏ hoặc
    thiếu evidence. Từ chối split khác dev bằng SplitError và min_size < 1
    bằng ValueError. Ví dụ 3 tác vụ cùng họ và tag đủ evidence tạo 1 cụm
    với min_size=3, còn 2 tác vụ tạo 0 cụm.

    Xem docs/GUIDE.md § CP1, docs/CONTRACTS.md § Hàm học viên.
    """
    if isinstance(min_size, bool) or not isinstance(min_size, int) or min_size < 1:
        raise ValueError("min_size phải là số nguyên lớn hơn hoặc bằng 1")

    grouped: dict[str, dict[str, list[dict]]] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("split") != "dev":
            raise SplitError("Chỉ được gom cụm lỗi từ trace tập dev")
        if row.get("passed", False):
            continue
        family = row.get("family")
        task_id = row.get("task_id")
        tag = _first_failed_tag(row)
        if not (isinstance(family, str) and family.strip() and isinstance(task_id, str) and task_id.strip() and tag):
            continue
        key = f"{family}:{tag}"
        tasks = grouped.setdefault(key, {})
        ev_list = tasks.setdefault(task_id, [])
        events = row.get("events")
        if isinstance(events, list):
            for event in events:
                if isinstance(event, dict) and event.get("type") == "test_result" and "suite" in event:
                    entry = {"task_id": task_id, "split": "dev", "event": dict(event)}
                    if entry not in ev_list:
                        ev_list.append(entry)

    clusters: list[Cluster] = []
    for key, tasks in grouped.items():
        task_ids = sorted(tasks.keys())
        if len(task_ids) < min_size:
            continue
        evidence: list[dict] = []
        for task_id in task_ids:
            evidence.extend(tasks[task_id])
        if len(evidence) < 2:
            continue
        clusters.append(Cluster(key=key, task_ids=task_ids, evidence=evidence, hypothesis="", split="dev"))

    clusters.sort(key=lambda item: (-len(item.task_ids), item.key))
    return clusters
