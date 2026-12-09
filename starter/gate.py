import math

# Cho sẵn: TraceRow.from_dict (harness/contracts.py) kiểm schema, kiểu và token
# của một dòng trace. paired_bootstrap_ci (harness/stats.py) cố định cách lấy mẫu.
from harness.contracts import TraceRow, is_hash
from harness.stats import paired_bootstrap_ci


class EvidenceError(ValueError):
    pass


def _validate_branch(rows: list[dict], expected_version: str, expected_config_hash: str, lock: dict) -> dict[str, TraceRow]:
    if not isinstance(rows, list):
        raise EvidenceError("Trace nhánh không phải danh sách")
    tasks = lock["tasks"]
    seen: dict[str, TraceRow] = {}
    for raw in rows:
        if not isinstance(raw, dict):
            raise EvidenceError("Dòng trace không phải đối tượng JSON")
        try:
            trace = TraceRow.from_dict(raw)
        except (TypeError, ValueError, KeyError) as exc:
            raise EvidenceError(f"Dòng trace sai hợp đồng: {exc}") from exc

        if trace.split != "val":
            raise EvidenceError(f"Sai split: cần 'val', nhận {trace.split!r}")
        if trace.version != expected_version:
            raise EvidenceError(f"Sai version: cần {expected_version!r}, nhận {trace.version!r}")
        if trace.task_id in seen:
            raise EvidenceError(f"Trùng task_id trong nhánh {expected_version}: {trace.task_id}")
        if trace.task_id not in tasks:
            raise EvidenceError(f"Thừa task_id ngoài lock: {trace.task_id}")

        meta = tasks[trace.task_id]
        if trace.config_hash != expected_config_hash:
            raise EvidenceError(f"Sai config_hash ở {trace.task_id} ({expected_version})")
        if trace.task_hash != meta["sha256"]:
            raise EvidenceError(f"Sai task_hash ở {trace.task_id}")
        if trace.family != meta["family"]:
            raise EvidenceError(f"Sai family ở {trace.task_id}")
        if type(meta["protected"]) is not bool or trace.protected != meta["protected"]:
            raise EvidenceError(f"Sai cờ protected ở {trace.task_id}")
        if trace.evaluator_hash != lock["evaluator_hash"]:
            raise EvidenceError(f"Sai evaluator_hash ở {trace.task_id}")
        if trace.budget_hash != lock["budget_hash"]:
            raise EvidenceError(f"Sai budget_hash ở {trace.task_id}")
        if not is_hash(trace.lock_hash) or trace.lock_hash != lock["lock_hash"]:
            raise EvidenceError(f"Sai lock_hash ở {trace.task_id}")

        call_ids = trace.usage.get("call_ids")
        if (
            not isinstance(call_ids, list)
            or not (1 <= len(call_ids) <= 3)
            or any(not isinstance(cid, str) or not cid for cid in call_ids)
            or len(set(call_ids)) != len(call_ids)
        ):
            raise EvidenceError(f"usage.call_ids không hợp lệ ở {trace.task_id}")

        if type(trace.pair_order) is not int or trace.pair_order < 0:
            raise EvidenceError(f"pair_order không hợp lệ ở {trace.task_id}")
        if not isinstance(trace.run_id, str) or not trace.run_id:
            raise EvidenceError(f"Thiếu run_id ở {trace.task_id}")

        seen[trace.task_id] = trace

    if set(seen) != set(tasks):
        missing = sorted(set(tasks) - set(seen))
        raise EvidenceError(f"Nhánh {expected_version} thiếu {len(missing)} tác vụ so với lock")
    return seen


def check_integrity(base: list[dict], cand: list[dict], lock: dict) -> None:
    """Nhận hai trace val và khóa tương ứng, trả None khi bằng chứng hợp lệ.

    lock có tasks (map task_id sang sha256, protected, family), lock_hash,
    base_hash, cand_hash, evaluator_hash, budget_hash. Mọi vi phạm sau, và mọi
    dòng làm TraceRow.from_dict ném lỗi, đều gây EvidenceError:

    1. Mỗi nhánh có đúng tập task_id của lock, không thiếu, trùng hoặc thừa.
    2. split là "val", version là "v0" ở base và "v1" ở cand.
    3. config_hash bằng base_hash hoặc cand_hash theo nhánh; task_hash, family,
       protected khớp mục tác vụ; evaluator_hash, budget_hash, lock_hash khớp.
    4. usage.call_ids là list gồm 1 đến 3 phần tử khác nhau.
    5. Cả hai nhánh cùng một bộ (mode, model, seed, run_id).
    6. pair_order: sắp task_id, cặp thứ i (từ 0) dùng hai số 2i và 2i+1. i chẵn
       thì v0 nhận 2i, i lẻ thì v1 nhận 2i. Ví dụ task a: v0=0, v1=1; task b:
       v1=2, v0=3.

    Ví dụ 39 trong 40 task_id là lỗi, CLI ghi ERROR và thoát 2.

    Xem docs/GUIDE.md § CP4, docs/CONTRACTS.md § Bằng chứng gate.
    """
    if not isinstance(lock, dict):
        raise EvidenceError("Tệp lock không hợp lệ")
    try:
        tasks = lock["tasks"]
        required_hashes = ("lock_hash", "base_hash", "cand_hash", "evaluator_hash", "budget_hash")
        for key in required_hashes:
            if not is_hash(lock[key]):
                raise EvidenceError(f"Khóa {key} không phải SHA-256 hợp lệ")
        if not isinstance(tasks, dict) or not tasks:
            raise EvidenceError("lock.tasks rỗng hoặc không hợp lệ")
        for task_id, meta in tasks.items():
            if not isinstance(task_id, str) or not isinstance(meta, dict):
                raise EvidenceError("Mục tác vụ trong lock không hợp lệ")
            for field in ("sha256", "protected", "family"):
                if field not in meta:
                    raise EvidenceError(f"lock.tasks[{task_id}] thiếu {field}")
    except KeyError as exc:
        raise EvidenceError(f"Lock thiếu trường bắt buộc: {exc}") from exc

    base_map = _validate_branch(base, "v0", lock["base_hash"], lock)
    cand_map = _validate_branch(cand, "v1", lock["cand_hash"], lock)

    conditions = {
        (trace.mode, trace.model, trace.seed, trace.run_id)
        for trace in (*base_map.values(), *cand_map.values())
    }
    if len(conditions) != 1:
        raise EvidenceError("Hai nhánh không cùng bộ (mode, model, seed, run_id)")

    for idx, task_id in enumerate(sorted(tasks)):
        expected_v0 = 2 * idx if idx % 2 == 0 else 2 * idx + 1
        expected_v1 = 2 * idx + 1 if idx % 2 == 0 else 2 * idx
        if base_map[task_id].pair_order != expected_v0 or cand_map[task_id].pair_order != expected_v1:
            raise EvidenceError(f"Sai thứ tự xen kẽ pair_order tại {task_id}")

    total_base = sum(t.usage["prompt_tokens"] + t.usage["completion_tokens"] for t in base_map.values())
    total_cand = sum(t.usage["prompt_tokens"] + t.usage["completion_tokens"] for t in cand_map.values())
    if total_base == 0 and total_cand != 0:
        raise EvidenceError("Mẫu số token của nhánh v0 bằng 0 trong khi v1 khác 0")


def paired_table(base, cand, protected: set[str]) -> dict:
    """Nhận hai trace đã kiểm và tập ID protected, trả bảng kết quả ghép cặp.

    Khóa kết quả gồm n11, b, c, n00, c_protected và flips. Ghép theo task_id
    dù thứ tự list khác nhau. Không có cặp đổi kết quả thì flips rỗng.
    Ví dụ 2 cặp từ trượt thành đạt và 1 cặp protected từ đạt thành trượt
    cho b=2, c=1, c_protected=1. Bằng chứng lỗi thuộc check_integrity.

    Xem docs/STATS.md § Bảng ghép cặp.
    """
    base_by_id = {row["task_id"]: row for row in base}
    cand_by_id = {row["task_id"]: row for row in cand}

    n11 = b = c = n00 = c_protected = 0
    flips: list[dict] = []

    for task_id in sorted(base_by_id):
        b_row = base_by_id[task_id]
        c_row = cand_by_id[task_id]
        before = bool(b_row["passed"])
        after = bool(c_row["passed"])
        is_protected = task_id in protected
        family = b_row.get("family", c_row.get("family", ""))

        if before and after:
            n11 += 1
        elif (not before) and after:
            b += 1
            flips.append({
                "task_id": task_id,
                "family": family,
                "direction": "b",
                "protected": is_protected,
            })
        elif before and (not after):
            c += 1
            if is_protected:
                c_protected += 1
            flips.append({
                "task_id": task_id,
                "family": family,
                "direction": "c",
                "protected": is_protected,
            })
        else:
            n00 += 1

    return {
        "n11": n11,
        "b": b,
        "c": c,
        "n00": n00,
        "c_protected": c_protected,
        "flips": flips,
    }


def mcnemar_exact(b: int, c: int) -> float:
    """Nhận số nguyên không âm b, c và trả xác suất McNemar exact hai phía.

    Giá trị nằm trong [0, 1]. Không có cặp bất đồng thì p=1. Đầu vào ngoài
    miền gây ValueError. Ví dụ b=10, c=4 cho p xấp xỉ 0,1796.

    Xem docs/STATS.md § McNemar exact.
    """
    if isinstance(b, bool) or isinstance(c, bool) or not isinstance(b, int) or not isinstance(c, int):
        raise ValueError("b và c phải là số nguyên không âm")
    if b < 0 or c < 0:
        raise ValueError("b và c phải không âm")
    m = b + c
    if m == 0:
        return 1.0
    k = min(b, c)
    numerator = 2 * sum(math.comb(m, i) for i in range(k + 1))
    denominator = 1 << m
    if numerator >= denominator:
        return 1.0
    return numerator / denominator


def decide(stats: dict, prereg: dict) -> tuple[str, list[str]]:
    """Nhận thống kê val hợp lệ và ngưỡng khóa, trả quyết định cùng lý do.

    ACCEPT khi thỏa mọi ngưỡng gate, danh sách lý do khi đó rỗng hoặc chứa
    ghi chú. REJECT trả đúng một chuỗi tiếng Việt cho mỗi ngưỡng bị vi phạm,
    chỉ áp alpha nếu require_significance bật. Giá trị bằng
    ngưỡng được chấp nhận. Ví dụ gain=3 với min_net_gain=4 cho REJECT,
    CLI thoát 1. EvidenceError và ERROR thuộc bước kiểm bằng chứng.

    Xem docs/BENCHMARK.md § Ngưỡng, docs/CONTRACTS.md § Bằng chứng gate.
    """
    reasons: list[str] = []

    net_gain = stats["b"] - stats["c"]
    if net_gain < prereg["min_net_gain"]:
        reasons.append(f"Tăng ròng b - c = {net_gain} nhỏ hơn ngưỡng tối thiểu {prereg['min_net_gain']}")

    broken = stats["c"]
    if broken > prereg["max_broken"]:
        reasons.append(f"Số bài bị làm hỏng c = {broken} vượt ngưỡng tối đa {prereg['max_broken']}")

    c_protected = stats["c_protected"]
    if c_protected > prereg["max_protected_broken"]:
        reasons.append(f"Hồi quy trên tác vụ protected = {c_protected} vượt ngưỡng {prereg['max_protected_broken']}")

    critical = stats["critical"]
    if critical > prereg["max_critical"]:
        reasons.append(f"Số lỗi nghiêm trọng critical = {critical} vượt ngưỡng {prereg['max_critical']}")

    token_inc = stats["token_increase_pct"]
    if token_inc > prereg["max_token_increase_pct"]:
        reasons.append(
            f"Mức tăng token {token_inc:.2f}% vượt ngưỡng tối đa {prereg['max_token_increase_pct']}%"
        )

    if prereg.get("require_significance") and stats["p_value"] > prereg["alpha"]:
        reasons.append(
            f"Giá trị p McNemar = {stats['p_value']:.4f} vượt mức ý nghĩa alpha = {prereg['alpha']}"
        )

    if reasons:
        return "REJECT", reasons
    return "ACCEPT", []
