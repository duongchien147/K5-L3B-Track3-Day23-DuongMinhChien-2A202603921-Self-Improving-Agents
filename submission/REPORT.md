# Báo cáo quyết định

## Điều kiện đo

| Mục | Ghi nhận |
|---|---|
| Mode và model thực dùng | Mode `mock`, model `qwen/qwen3-coder-30b-a3b-instruct` (seed `2311`, `temperature = 0`, 110 lượt gọi trong `results/llm_usage.jsonl`, tổng 54.472 token, chi phí 0 USD, 107 tệp cache đã xuất tại `results/llm_cache/`). |
| Lý do chọn ngưỡng trước val | Chốt trước khi tạo ứng viên và trước khi chạy val: `min_net_gain = 4` (+10 pp trên 40 cặp để mức tăng rõ ràng), `max_broken = 2` (tránh mức tăng ròng che giấu nhiều hồi quy), `max_protected_broken = 0` và `max_critical = 0` (không chấp nhận làm hỏng tác vụ quan trọng hay lỗi nghiêm trọng), `max_token_increase_pct = 20` (ngăn nhồi thêm context quá dài), `require_significance = false` với `alpha = 0,10` (vẫn báo cáo đầy đủ McNemar exact p và CI 90 %, không chặn cứng theo p trên mẫu nhỏ n = 40), `smoke_required = 3` (bản đích phải qua đủ 3/3 smoke). |
| Có dùng ứng viên mẫu hoặc sửa tay không | Không dùng ứng viên mẫu (`used_example: false`) và không sửa tay sau khi sinh (`edited_by_human: false`). Ứng viên `v1` được tạo hoàn toàn từ `submission/idea.json` (dựa trên trace `dev` và `tasks/dev/`) thông qua `python run.py propose`. |

## Bảng từ bằng chứng

Chạy `python run.py report-tables` để sinh bảng sau. Không sửa tay.

<!-- tables:auto -->
| Chỉ số | Kết quả |
|---|---|
| Ứng viên | v1 |
| Tệp thay đổi | system_prompt.md |
| SHA-256 cấu hình v0 | 964ede15b100d6215f1234a16d2165c93deacaf6119de153417ed8f2e63e973c |
| SHA-256 cấu hình ứng viên | c939f9d8592d6edaece11a443f140f00526e60c8a60b4732174dc82ffb1a907e |
| Cụm dev | chunk:edge_empty (3), dedupe:edge_order (3), moving_average:edge_window (3) |
| Dự đoán Δpass | 17.5 pp |
| Dự đoán Δtoken | 11.5 % |
| Cùng đạt / cải thiện b / hồi quy c / cùng trượt | 19 / 8 / 1 / 12 |
| Hồi quy protected | 0 |
| Δpass | 17,50 pp |
| McNemar exact p | 0,0391 |
| Khoảng tin cậy 90 % | 7,50 đến 30,00 pp |
| Δtoken | 11,65 % |
| Quyết định | ACCEPT |
| Rollback | v0, smoke 3/3 |
<!-- /tables:auto -->

## Lập luận

| Mục | Phân tích |
|---|---|
| Mỗi câu thêm vào dựa trên bằng chứng dev nào (task_id, bạn thấy gì) | `candidates/v1.diff` thêm đúng 2 câu tiếng Anh vào cuối `system_prompt.md` (giữ nguyên toàn bộ phần còn lại của v0): (1) *"For chunking batches, keep the final partial batch and raise ValueError on empty input or nonpositive size."* dựa trên cụm `chunk:edge_empty` gồm `dev-chunk-50ce085b3a`, `dev-chunk-5a0b7d48d0`, `dev-chunk-f227677edf` — cả 3 đều qua `visible` ở attempt 1 nhưng trượt `evaluator` với tag `edge_empty` do `v0` thiếu quy tắc từ chối đầu vào rỗng / `size <= 0` dù `issue.md` yêu cầu rõ; (2) *"For moving averages, reject a nonpositive window or a window longer than the input, including empty input."* dựa trên cụm `moving_average:edge_window` gồm `dev-moving-average-67f4d2b7bd`, `dev-moving-average-e03ee8f35c`, `dev-moving-average-fb26dc304b` — cả 3 qua `visible` nhưng trượt `evaluator` ở tag `edge_window` do thiếu kiểm tra biên `window <= 0` hoặc lớn hơn độ dài chuỗi (gồm chuỗi rỗng). Phạm vi được cố ý khóa theo từng họ để không ảnh hưởng họ cho phép đầu vào rỗng như `paginate`. |
| Quyết định là gì, mỗi lý do ứng với ngưỡng nào | Quyết định: **`ACCEPT`** (mã thoát `0`, `reasons: []`, chạy lại `gate` 2 lần ra kết quả y hệt). Đối chiếu từng ngưỡng đã khóa trong `PREREG.json`: (1) `min_net_gain`: `b - c = 8 - 1 = 7 >= 4` (Đạt); (2) `max_broken`: `c = 1 <= 2` (Đạt); (3) `max_protected_broken`: `c_protected = 0 <= 0` (Đạt); (4) `max_critical`: `critical = 0 <= 0` (Đạt); (5) `max_token_increase_pct`: `Δtoken = +11,65 % <= 20 %` (Đạt); (6) `require_significance = false` với `alpha = 0,10`: không khóa cứng theo p, nhưng thực tế McNemar exact `p = 0,0391 <= 0,10` và CI 90 % `[7,50; 30,00] pp` đều hoàn toàn dương; (7) `smoke_required = 3`: đạt `3/3` khi `release --approve` và khi `rollback-drill` về `v0`. |
| Δpass và Δtoken: dự đoán so với đo thật | **Δpass:** dự đoán `+17,5 pp`, đo thật `+17,50 pp` (`v0` đạt 20/40, `v1` đạt 27/40, tăng ròng +7/40 cặp; sai lệch `0,00 pp`). Tuy tổng Δpass khớp tuyệt đối với dự đoán, cơ cấu cải thiện thực tế lại khác giả thuyết: chỉ họ `chunk` tăng mạnh (+3/5) trong khi `moving_average` không tăng (0/5), bù lại có +5 bài cải thiện ở 5 họ khác và -1 hồi quy ở `merge_config`. **Δtoken:** dự đoán `+11,5 %`, đo thật `+11,65 %` (tăng từ 466,55 lên 520,925 token/tác vụ, tức +54,375 token/tác vụ — rất sát ước lượng +53 token từ ~215 ký tự thêm vào prompt, lệch chỉ `+0,15` điểm phần trăm và thấp hơn xa trần `20 %`). |
| Bài nào đổi đạt/trượt, thuộc nhóm lỗi nào. Nêu ít nhất một bài bị làm hỏng (c), nếu không có ghi c = 0 | Tổng cộng có **9 tác vụ đổi kết quả (flip)**: **8 cải thiện (`b = 8`)** và **1 hồi quy (`c = 1`, `c_protected = 0`)**. Nhóm `b`: (1) họ `chunk` cải thiện 3/5 bài (từ 0/5 lên 3/5): `val-chunk-09ac7d7dec`, `val-chunk-89d0ae5397` (`protected = true`), `val-chunk-aca6163b3d` (đều hết lỗi `edge_empty`); (2) cải thiện thêm 1 bài mỗi họ ở 5 họ khác: `val-merge-config-ab1d9cd77f` (`merge_config`, `edge_none`), `val-normalize-name-9e8f1ddaab` (`normalize_name`, `edge_unicode`), `val-paginate-2f5a39369a` (`paginate`, `edge_bounds`), `val-parse-ts-8ddd7cdd5c` (`parse_ts`, `edge_tz`), `val-round-money-a9c0827bec` (`round_money`, `edge_rounding`). Nhóm `c` (bị làm hỏng): **`val-merge-config-42f448b180`** (họ `merge_config`, `protected = false`) — `v0` đạt toàn bộ test nhưng `v1` trượt ca biên `edge_none`. Hai họ `moving_average` (0/5 → 0/5) và `dedupe` (0/5 → 0/5) không có flip nào. |
| Val còn hạn chế gì (ít mẫu, thiên lệch khi chọn ứng viên) | (1) **Ít mẫu:** `val` chỉ có `n = 40` tác vụ (5 bài/họ, 8 bài `protected`), khiến CI 90 % còn rộng (`7,50` đến `30,00 pp`) và không đủ lực thống kê để tách bạch hiệu ứng thực trên từng họ riêng lẻ (chỉ cần 1–2 bài đổi kết quả là đảo chiều 20–40 % điểm của một họ). (2) **Thiên lệch chọn ứng viên (winner's curse / selection bias):** dù vòng này chỉ khóa và chấm đúng 1 ứng viên trước khi xem `val`, nếu lặp lại nhiều vòng tối ưu trên cùng tập `val` rồi giữ ứng viên điểm cao nhất, `val` sẽ mất tính độc lập và ước lượng Δpass sẽ bị thổi phồng do nhiễu chọn mẫu. (3) **Giới hạn mô phỏng `mock`:** các bản vá trong mode `mock` là tất định theo từ khóa/hash, chưa phản ánh độ biến thiên ngẫu nhiên của LLM thật khi chạy `live`. |
| Held-out so với val, chưa có thì ghi CHƯA ĐO | **CHƯA ĐO.** Đã hoàn tất `results/FREEZE.json` (`active = v0`, `candidate_hash = c939f9d8592d6edaece11a443f140f00526e60c8a60b4732174dc82ffb1a907e`, `commit = 6c0280d2b523c3541a302bd1ceb611d796739594`) để giảng viên đo held-out độc lập trên cả `v0` và ứng viên `v1` đã khóa sau khi nộp. |
| Bước tiếp theo và cách kiểm chứng | **Với kết quả `ACCEPT` hiện tại:** chờ đối chiếu held-out sau freeze; ở vòng cải tiến tiếp theo (trên workspace mới, PREREG mới), nhắm cụ thể vào 2 cụm còn 0/5 trên val là `moving_average:edge_window` và `dedupe:edge_order`, đồng thời kiểm nghiệm lại ở mode `live` qua nhiều lượt (tính `pass@3`, `pass^3`) và giám sát hồi quy trên `merge_config`. **Nếu gặp `REJECT`:** tuyệt đối giữ nguyên `ACTIVE = v0`, không sửa `PREREG.json` hay viết lại ứng viên trên cùng workspace đã xem `val`; đọc từng lý do vi phạm trong `gate_report.json` (tăng ròng thấp, `c > 2`, hỏng bài `protected`, hay vượt `Δtoken`), quay lại trace `dev` để thu hẹp/diễn đạt lại chỉ dẫn (hoặc tách thành `skills/*.md` ngắn gọn chuyên biệt), tạo vòng mới trên bản sao sạch và kiểm chứng lại trên tập độc lập (`val_b` / held-out) trước khi xin duyệt release. |
