"""复盘盒子桌面 APP 启动器。

双击 exe 后：启动内置 Streamlit 服务 -> 等待就绪 -> 自动打开默认浏览器。
数据保存在 exe 同级的 data/fupan.db，升级/重启不会丢失。
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

SERVER_FLAG = "--streamlit-server"


def resource_root() -> Path:
    """打包后只读资源目录（web/ 与初始 data/）。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent


def user_root() -> Path:
    """可写数据目录（exe 同级）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def prepare() -> tuple[Path, int]:
    root = resource_root()
    data_dir = user_root() / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ["FUPAN_DATA_DIR"] = str(data_dir)
    os.environ.setdefault("FUPAN_INIT_DAYS", "5")
    os.environ.setdefault("FUPAN_MAX_CONCEPTS", "80")
    os.environ.setdefault("FUPAN_FETCH_HIST_OHLC", "0")
    os.environ.setdefault("FUPAN_HIST_SOURCE", "tx")
    os.environ["STREAMLIT_GLOBAL_DEVELOPMENT_MODE"] = "false"

    bundled_db = root / "data" / "fupan.db"
    target_db = data_dir / "fupan.db"
    if bundled_db.exists() and not target_db.exists():
        shutil.copy2(bundled_db, target_db)
    return root, free_port()


def run_server(root: Path, port: int) -> None:
    from streamlit.web.cli import main as st_main

    app_path = root / "web" / "app.py"
    sys.argv = [
        "streamlit", "run", str(app_path),
        "--global.developmentMode=false",
        "--server.port", str(port),
        "--server.address", "127.0.0.1",
        "--server.headless", "true",
        "--browser.gatherUsageStats", "false",
    ]
    st_main()


def wait_ready(port: int, timeout: int = 90) -> bool:
    url = f"http://127.0.0.1:{port}/_stcore/health"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.read().strip() == b"ok":
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == SERVER_FLAG:
        port = int(os.environ.get("FUPAN_PORT", "8501"))
        run_server(resource_root(), port)
        return

    root, port = prepare()
    env = os.environ.copy()
    env["FUPAN_PORT"] = str(port)
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, SERVER_FLAG]
    else:
        cmd = [sys.executable, str(Path(__file__).resolve()), SERVER_FLAG]

    proc = subprocess.Popen(cmd, cwd=str(root), env=env)
    url = f"http://127.0.0.1:{port}"
    print("复盘盒子启动中…")
    print(f"访问地址：{url}")
    print(f"数据文件：{user_root() / 'data' / 'fupan.db'}")

    if wait_ready(port):
        webbrowser.open(url)
        print("已打开浏览器。关闭此窗口即可停止服务。")
    else:
        print("服务启动超时，请检查防火墙或端口占用。")

    try:
        proc.wait()
    except KeyboardInterrupt:
        proc.terminate()


if __name__ == "__main__":
    main()
