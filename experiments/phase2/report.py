import argparse
import csv
import json
import os
from pathlib import Path
import tempfile

from experiments.phase2.environment import write_json
from experiments.phase2.results import experiment_summary


def flatten(row: dict) -> dict:
    result = {key: row.get(key) for key in ["variant", "scenario", "users", "repeat", "valid", "completed_rps",
              "successful_booking_rps", "committed_booking_rps", "unexpected_failure_ratio", "infrastructure_error", "waves_per_second",
              "booking_rejection_ratio", "failure_including_rejections_ratio", "successful_booking_ratio",
              "no_http_response", "client_timeouts", "http_500", "other_503", "http_5xx", "http_409",
              "winning_waves_per_second", "no_winner_wave_ratio", "unexpected_waves"]}
    result.update({key: row.get("server_metrics", {}).get(key) for key in
                   ["sql_per_request", "sql_queries", "cache_hit_ratio", "cache_errors", "pool_timeouts",
                    "booking_admitted", "booking_rejected"]})
    for component in ["api", "postgres", "redis", "load"]:
        data = row.get("resources", {}).get(component, {})
        for field in ["cpu_mean_percent", "rss_sampled_peak_bytes"]:
            result[f"{component}_{field}"] = data.get(field)
    for group, data in row.get("groups", {}).items():
        for field in ["count", "p50_ms", "p95_ms", "p99_ms"]:
            result[f"{group}_{field}"] = data.get(field)
    for key in ("idempotency_rows", "idempotency_bytes", "idempotency_pending"):
        if key in row.get("integrity", {}):
            result[key] = row["integrity"][key]
    return result


def _csv(path: Path, rows: list[dict]):
    fields = list(dict.fromkeys(key for row in rows for key in row)) or ["variant", "scenario", "users"]
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def generate_report(root: Path) -> dict:
    metadata = json.loads((root / "experiment.json").read_text())
    rows = [json.loads(path.read_text()) for path in sorted(root.glob("[0-9]*/result.json"))]
    expected = metadata["matrix"]
    summary = experiment_summary(metadata, rows)
    idempotency_profile = metadata["profile"].startswith("idempotency-")
    seat_hold_profile = metadata["profile"].startswith("seat-hold-")
    booking_profile = metadata["profile"].startswith("booking-") or idempotency_profile or seat_hold_profile
    variants = sorted({spec["variant"] for spec in expected})
    scenarios = ("H1", "H2", "H3") if seat_hold_profile else ("R1", "R2", "R3", "R4")
    write_json(root / "summary.json", summary)
    _csv(root / "runs.csv", [flatten(row) for row in rows])
    _csv(root / "summary.csv", [{k: v for k, v in group.items() if k != "latencies"} for group in summary["groups"]])
    if booking_profile:
        timing = []
        for row in rows:
            for stage, data in row.get("server_metrics", {}).get("booking_timing", {}).items():
                timing.append({**{k: row[k] for k in ("variant", "scenario", "users", "repeat", "valid")},
                               "stage": stage, "count": data["count"],
                               "mean_ms": data["sum_seconds"] * 1000 / data["count"],
                               "p95_upper_ms": data["p95_upper_ms"]})
        _csv(root / "booking-timing.csv", timing)

    # Chỉ định cache có quyền ghi để worker Kaggle không đụng tới thư mục cá nhân.
    os.environ.setdefault("MPLCONFIGDIR", str(Path(tempfile.gettempdir()) / "cinema-phase2-matplotlib"))
    # Matplotlib đọc MPLBACKEND khi import; Kaggle có thể truyền backend inline cho tiến trình con.
    os.environ["MPLBACKEND"] = "Agg"
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    label = "Thí nghiệm Kaggle CPU" if metadata["canonical"] else "Kiểm tra cục bộ — không dùng kết luận Pha 2"
    figure, axes = plt.subplots(2, 2, figsize=(12, 8))
    if seat_hold_profile:
        axes.flat[-1].set_visible(False)
    for scenario, axis in zip(scenarios, axes.flat):
        metric = "committed_booking_rps" if seat_hold_profile else "completed_rps"
        for variant in variants:
            groups = sorted((g for g in summary["groups"] if g["scenario"] == scenario and g["variant"] == variant
                             and f"{metric}_median" in g), key=lambda g: g["users"])
            if groups:
                axis.errorbar([g["users"] for g in groups], [g[f"{metric}_median"] for g in groups],
                              yerr=[[g[f"{metric}_median"] - g[f"{metric}_min"] for g in groups],
                                    [g[f"{metric}_max"] - g[f"{metric}_median"] for g in groups]],
                              marker="o", capsize=3, label=variant)
        axis.set(title=scenario + (" — gồm phản hồi 409" if scenario == "R3" else ""), xlabel="Người dùng đồng thời",
                 ylabel="Đơn xác nhận / giây" if seat_hold_profile else "Phản hồi hoàn thành / giây")
        axis.grid(alpha=.25)
        if axis.lines:
            axis.legend()
    figure.suptitle(label)
    figure.tight_layout()
    figure.savefig(root / "throughput.png", dpi=180)
    figure.savefig(root / "throughput.svg")
    plt.close(figure)

    latency, axes = plt.subplots(2, 2, figsize=(12, 8))
    target_groups = {"R1": ["read:200"], "R2": ["write:201"], "R3": ["conflict:201", "conflict:409"], "R4": ["read:200", "write:201"]}
    if seat_hold_profile:
        axes.flat[-1].set_visible(False)
        target_groups = {"H1": ["hold:201", "confirm:201"],
                         "H2": ["hold_conflict:201", "hold_conflict:409", "confirm:201"],
                         "H3": ["hold:201", "confirm:201"]}
    for scenario, axis in zip(scenarios, axes.flat):
        for variant in variants:
            for name in target_groups[scenario]:
                groups = sorted((g for g in summary["groups"] if g["scenario"] == scenario and g["variant"] == variant and name in g["latencies"]), key=lambda g: g["users"])
                if groups:
                    axis.plot([g["users"] for g in groups], [g["latencies"][name]["p95_median_ms"] for g in groups], marker="o", label=f"{variant} {name}")
        axis.set(title=scenario, xlabel="Người dùng đồng thời", ylabel="Median p95 qua các lần lặp (ms)")
        axis.grid(alpha=.25)
        if axis.lines:
            axis.legend(fontsize=7)
    latency.suptitle(label)
    latency.tight_layout()
    latency.savefig(root / "latency.png", dpi=180)
    latency.savefig(root / "latency.svg")
    plt.close(latency)

    resources, axes = plt.subplots(2, 1, figsize=(13, 7))
    # Dùng thời gian tích lũy để hiển thị mọi lượt chạy, kể cả lượt không hợp lệ.
    origin = None
    colors = {"api": "tab:blue", "postgres": "tab:orange", "redis": "tab:green", "load": "tab:red"}
    observed_components = set()
    for directory in sorted(root.glob("[0-9]*")):
        path = directory / "resources.csv"
        if not path.is_file():
            continue
        with path.open() as stream:
            samples = list(csv.DictReader(stream))
        for component in ["api", "postgres", "redis", "load"]:
            selected = [r for r in samples if r["component"] == component]
            if not selected:
                continue
            observed_components.add(component)
            if origin is None:
                origin = float(selected[0]["monotonic"])
            elapsed = [float(r["monotonic"]) - origin for r in selected]
            axes[0].plot(elapsed, [float(r["cpu_percent"]) for r in selected], color=colors[component], linewidth=.8)
            axes[1].plot(elapsed, [int(r["rss_bytes"]) / 1024**2 for r in selected], color=colors[component], linewidth=.8)
    if observed_components:
        from matplotlib.lines import Line2D
        axes[0].legend(handles=[Line2D([0], [0], color=colors[c], label=c) for c in colors if c in observed_components])
    axes[0].set(ylabel="CPU (% một lõi logic)")
    axes[1].set(xlabel="Thời gian toàn thí nghiệm (giây)", ylabel="Tổng RSS lấy mẫu (MiB)")
    for axis in axes:
        axis.grid(alpha=.25)
    resources.suptitle(label + " — tài nguyên theo thời gian, gồm cả lượt lỗi")
    resources.tight_layout()
    resources.savefig(root / "resources.png", dpi=180)
    resources.savefig(root / "resources.svg")
    plt.close(resources)

    comparisons = []
    index = {(g["variant"], g["scenario"], g["users"]): g for g in summary["groups"]}
    pairs = ([("D1", "D0"), ("D2", "D1"), ("D2", "D0"), ("D-limit", "D0")] if booking_profile
             else [("B", "A"), ("C", "A"), ("D", "C"), ("D", "B"), ("D", "A")])
    if seat_hold_profile:
        pairs = [("D-seat", "D-showtime")]
    elif idempotency_profile:
        pairs = [("D-keyed", "D0")]
    compare_metric = "committed_booking_rps_median" if seat_hold_profile else "completed_rps_median"
    for scenario in scenarios:
        for users in sorted({g["users"] for g in summary["groups"]}):
            for after, before in pairs:
                left, right = index.get((after, scenario, users)), index.get((before, scenario, users))
                if left and right and right.get(compare_metric):
                    comparisons.append({"scenario": scenario, "users": users, "comparison": f"{after}/{before}",
                                        "rps_change_percent": (left[compare_metric] / right[compare_metric] - 1) * 100,
                                        "successful_booking_rps_after": left.get("successful_booking_rps_median"),
                                        "successful_booking_rps_before": right.get("successful_booking_rps_median"),
                                        "committed_booking_rps_after": left.get("committed_booking_rps_median"),
                                        "committed_booking_rps_before": right.get("committed_booking_rps_median"),
                                        "after_repeats": left["repeats"], "before_repeats": right["repeats"]})
    _csv(root / "comparisons.csv", comparisons)

    method = ("Phép đo dùng cùng snapshot dữ liệu và cấu hình môi trường. "
              "R1 đọc danh mục, R2 đặt ghế khác nhau, R3 tranh cùng ghế theo vòng và R4 kết hợp đọc và ghi.")
    if seat_hold_profile:
        status = ("Đã đủ ma trận so sánh khóa giữ ghế trên Kaggle." if summary["seat_hold_comparison_complete"]
                  else "Đã đủ ma trận mốc giữ ghế trên Kaggle." if summary["seat_hold_baseline_complete"]
                  else f"Chế độ {metadata['profile']}. Chưa có ma trận mốc đầy đủ trên Kaggle.")
        architecture = ("D-showtime khóa độc quyền theo suất chiếu. D-seat khóa theo ghế. "
                        "Cả hai dùng hai worker, Redis, phiên xác thực riêng và tối đa tám kết nối PostgreSQL.")
        method = ("Mỗi khách thử giữ ghế rồi xác nhận. H1 dùng các ghế riêng trong cùng suất, H2 cho cả đợt tranh một ghế "
                  "và H3 dùng các suất khác nhau. Dùng committed_booking_rps để đo đơn đã commit. "
                  "Thời gian lấy khóa gồm thời gian thực thi câu lệnh lấy khóa và thời gian chờ tại PostgreSQL.")
    elif idempotency_profile:
        status = ("Đã đủ ma trận đo chi phí idempotency trên Kaggle." if summary["idempotency_cost_complete"]
                  else f"Chế độ {metadata['profile']}. Chưa có ma trận đo chi phí đầy đủ trên Kaggle.")
        architecture = ("D0 đặt ghế không gửi key. D-keyed gửi một key mới cho mỗi đơn. Cả hai dùng cấu hình D0. "
                        "Dùng committed_booking_rps để đo đơn đã commit, kể cả khi client mất phản hồi. "
                        "Số hàng và kích thước bảng kể cả index sau mỗi lượt có trong runs.csv.")
    elif booking_profile:
        status = ("Đã đủ ma trận so sánh đặt vé trên Kaggle." if summary["booking_followup_complete"]
                  else f"Chế độ {metadata['profile']}. Chưa có ma trận so sánh đặt vé đầy đủ trên Kaggle.")
        architecture = ("D0 là cấu hình D đối chứng. D1 tách session xác thực. D2 kết hợp D1 và giới hạn 4 yêu cầu mỗi worker. "
                        "D-limit chỉ bật giới hạn. Mọi biến thể dùng 2 worker, Redis và tối đa 8 kết nối PostgreSQL.")
    else:
        status = "Trạng thái Pha 2: " + ("đủ ma trận đo chính." if summary["primary_complete"] else "**chưa hoàn tất thí nghiệm Kaggle chính**.")
        architecture = "A: một worker, không cache. B: một worker và Redis cache-aside. C: hai worker, không cache. D: hai worker và Redis. Tổng ngân sách pool API là tám kết nối trong mọi biến thể."
    lines = ["# Đánh giá kiến trúc backend", "", f"Nguồn: {label}.", "", status, "",
             f"Lượt quan sát: {len(rows)}/{len(expected)}; hợp lệ: {summary['valid_runs']}; không hợp lệ: {summary['invalid_runs']}.", "",
             "## Kiến trúc và phương pháp", "",
             architecture, "",
             method, "",
             "## Kết quả hợp lệ", "",
             f"| Biến thể | Kịch bản | Người dùng | Số lần | {'Đơn xác nhận/giây' if seat_hold_profile else 'Phản hồi/giây'} | Min–max |",
             "|---|---|---:|---:|---:|---|"]
    metric = "committed_booking_rps" if seat_hold_profile else "completed_rps"
    for group in summary["groups"]:
        if f"{metric}_median" in group:
            lines.append(f"| {group['variant']} | {group['scenario']} | {group['users']} | {group['repeats']} | {group[f'{metric}_median']:.2f} | {group[f'{metric}_min']:.2f}–{group[f'{metric}_max']:.2f} |")
    if seat_hold_profile:
        lines.extend(["", "Xem runs.csv để đối chiếu p95 của giữ ghế và xác nhận, phản hồi 409, lỗi 5xx và timeout.",
                      "booking-timing.csv ghi trung bình và cận trên p95 của thời gian lấy khóa riêng cho hai thao tác."])
    elif booking_profile:
        protocol = metadata.get("load_protocol", {})
        if (period := protocol.get("user_period_seconds")) and period > 0:
            lines.extend(["", f"Bộ tạo tải dùng chu kỳ tối thiểu {period:g} giây mỗi người dùng ảo cho mọi biến thể."])

        def number(value, scale=1):
            return f"{value * scale:.2f}" if value is not None else "—"

        lines.extend(["", "| Biến thể | Kịch bản | Người dùng | Vé/giây | p95 đọc (ms) | p95 đặt thành công (ms) | Lỗi ngoài dự kiến (%) | Từ chối (%) | Lỗi gồm từ chối (%) |",
                      "|---|---|---:|---:|---:|---:|---:|---:|---:|"])
        for group in summary["groups"]:
            latencies = group["latencies"]
            booking_status = "conflict:201" if group["scenario"] == "R3" else "write:201"
            booking_metric = "committed_booking_rps_median" if idempotency_profile else "successful_booking_rps_median"
            values = (number(group.get(booking_metric)),
                      number(latencies.get("read:200", {}).get("p95_median_ms")),
                      number(latencies.get(booking_status, {}).get("p95_median_ms")),
                      number(group.get("unexpected_failure_ratio_median"), 100),
                      number(group.get("booking_rejection_ratio_median"), 100),
                      number(group.get("failure_including_rejections_ratio_median"), 100))
            lines.append(f"| {group['variant']} | {group['scenario']} | {group['users']} | " + " | ".join(values) + " |")
        lines.extend(["", "Xem summary.csv để đối chiếu min–max, số vòng có người thắng và tỷ lệ vòng không có 201.",
                      "503 kiểm soát tải được đếm riêng theo mã booking_overloaded. RPS tổng gồm cả phản hồi này.",
                      "booking-timing.csv ghi trung bình và giới hạn trên của bucket p95 theo từng lượt. Ô trống ở p95 có thể do mẫu rơi vào bucket vô hạn."])
    lines.extend(["", "## Lượt không hợp lệ", ""])
    for row in rows:
        if not row.get("valid"):
            lines.append(f"- {row['variant']}/{row['scenario']}/{row['users']}/lần {row['repeat']}: lỗi hạ tầng={row.get('infrastructure_error') or 'không'}; lỗi workload={row.get('errors', [])}; tài nguyên={json.dumps(row.get('resources', {}), ensure_ascii=False)}.")
    if not summary["invalid_runs"]:
        lines.append("Không ghi nhận lượt không hợp lệ trong phần đã chạy.")
    lines.extend(["", "## Cách đọc và giới hạn", "",
                  ("- Phản hồi 409 dự kiến trong H2 được đếm riêng. Đối chiếu số lần xác nhận với dữ liệu PostgreSQL sau mỗi lượt."
                   if seat_hold_profile else
                   "- RPS của R3 bao gồm 409; số vé thành công nằm riêng trong successful_booking_rps. Tính đúng đắn được đối chiếu với database sau mỗi lượt."),
                  "- p95/p99 phân theo nhóm kết quả trong runs.csv; không lấy trung bình percentile của worker. comparisons.csv chứa thay đổi throughput của các cặp kiến trúc, chưa phải kết luận ý nghĩa thống kê.",
                  "- SQL/request và cache hit ratio lấy từ chênh lệch metrics sau warm-up đến hết drain; cửa sổ này có thể dài hơn cửa sổ throughput 45 giây để hoàn tất vòng tranh chấp.",
                  "- CPU phần trăm tính theo một CPU logic; RSS là tổng RSS tiến trình và có thể tính lặp vùng nhớ dùng chung. Đỉnh bộ nhớ là giá trị lấy mẫu mỗi giây.",
                  "- Thiếu quan sát PostgreSQL/Redis trong kiểm tra dịch vụ ngoài được để trống, không thay bằng số 0. Các lượt không hợp lệ vẫn có trong runs.csv và không được dùng vẽ so sánh.",
                  "- Dữ liệu danh mục cache có thể cũ tối đa 120 giây; các dữ liệu ghế và đơn vé không cache. Redis hỏng được fallback về PostgreSQL.",
                  "- Số người dùng của Locust là concurrency, không phải RPS đặt trước. Chưa bão hòa ở mức tải cao nhất không chứng minh công suất tối đa.",
                  "- Kết quả trên một máy không chứng minh khả năng chịu lỗi nhiều máy hoặc tính sẵn sàng cao. Kết quả kiểm tra cục bộ không thay thế phép đo Kaggle CPU.", ""])
    (root / "report.md").write_text("\n".join(lines), encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output_root", type=Path)
    args = parser.parse_args()
    summary = generate_report(args.output_root)
    print(json.dumps({key: summary[key] for key in ["valid_runs", "invalid_runs", "primary_complete",
                                                  "booking_followup_complete", "idempotency_cost_complete",
                                                  "seat_hold_baseline_complete", "seat_hold_comparison_complete"]}))


if __name__ == "__main__":
    main()
