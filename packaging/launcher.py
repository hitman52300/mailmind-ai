"""MailMind AI desktop launcher (used by the packaged MailMindAI.exe).

Starts the Streamlit app on a free local port and opens it in the default browser.
All data (database, vectors, logs, encryption key, optional .env) is stored in
%LOCALAPPDATA%\\MailMindAI, never next to the program files. Close this window to stop MailMind.
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path


def _bundle_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def _data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    d = Path(os.environ.get("MAILMIND_HOME") or Path(base) / "MailMindAI")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _free_port(preferred: int = 8501) -> int:
    for port in [preferred] + list(range(8502, 8600)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _open_when_ready(url: str, port: int) -> None:
    for _ in range(120):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.5)
    webbrowser.open(url)


def selftest(bundle: Path) -> int:
    """MailMindAI.exe --selftest : run Demo Mode end to end without a browser and report."""
    from backend.database.connection import init_db
    from backend.services.app_service import MailMindService

    init_db()
    uid = MailMindService.demo_login(load=True)
    svc = MailMindService(uid)
    dash = svc.dashboard()
    ans = svc.ask("When is the DBMS assignment due?")
    print("dashboard keys:", ", ".join(sorted(dash)[:8]))
    print("answer:", ans.get("answer", "")[:160].replace("\n", " "))
    ok = "05 Dec" in ans.get("answer", "")
    try:
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file(str(bundle / "app.py"), default_timeout=120).run()
        btn = [b for b in at.button if b.label == "Enter Demo Mode"]
        btn[0].click().run()
        errors = [e.value for e in at.exception]
        print("ui:", "ok" if not errors else f"errors {errors[:2]}")
        ok = ok and not errors
    except Exception as exc:  # report, do not hide
        print("ui test failed:", repr(exc))
        ok = False
    print("SELFTEST", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def main() -> None:
    bundle = _bundle_dir()
    data = _data_dir()
    os.environ["MAILMIND_HOME"] = str(data)
    os.environ.setdefault("STREAMLIT_BROWSER_GATHER_USAGE_STATS", "false")
    if str(bundle) not in sys.path:
        sys.path.insert(0, str(bundle))
    os.chdir(data)
    if "--selftest" in sys.argv:
        sys.exit(selftest(bundle))

    port = _free_port()
    url = f"http://localhost:{port}"
    print("MailMind AI is starting...")
    print(f"  App:  {url}")
    print(f"  Data: {data}")
    print("Close this window to stop MailMind AI.\n")
    threading.Thread(target=_open_when_ready, args=(url, port), daemon=True).start()

    from streamlit.web import cli as stcli

    sys.argv = [
        "streamlit", "run", str(bundle / "app.py"),
        "--global.developmentMode=false",
        "--server.headless=true",
        "--server.address=127.0.0.1",
        f"--server.port={port}",
        "--server.fileWatcherType=none",
        "--browser.gatherUsageStats=false",
        "--theme.base=light",
    ]
    sys.exit(stcli.main())


if __name__ == "__main__":
    main()
