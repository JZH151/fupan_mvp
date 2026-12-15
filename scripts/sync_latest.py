"""命令行增量同步：把库内数据刷新到最新交易日，供 GitHub Actions 定时任务调用。

用法：python scripts/sync_latest.py [--days N]
只拉取缺失的交易日，不强制重拉；已是最新时直接返回。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("FUPAN_HIST_SOURCE", "tx")
os.environ.setdefault("FUPAN_FETCH_HIST_OHLC", "0")
os.environ.setdefault("FUPAN_MAX_CONCEPTS", "80")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=2, help="向前检查的自然工作日数")
    args = parser.parse_args()

    from data_pipeline import db
    from data_pipeline.fetch_daily import refresh_latest
    from data_pipeline.sentiment import compute_all_sentiment

    try:
        info = refresh_latest(days=args.days, force=False)
    except Exception as exc:  # noqa: BLE001 - 定时任务里也要明确打印失败原因
        print(f"[sync] refresh_latest 失败: {exc}", file=sys.stderr)
        return 1

    print(f"[sync] updated={info.get('updated')} latest={info.get('latest')} "
          f"new_dates={info.get('new_dates')} errors={info.get('errors')}")
    try:
        compute_all_sentiment()
    except Exception as exc:  # noqa: BLE001
        print(f"[sync] 情绪补算失败: {exc}", file=sys.stderr)
    print(f"[sync] 库内交易日: {db.get_available_dates()[:5]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
