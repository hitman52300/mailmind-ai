# PyInstaller spec for MailMindAI.exe. Build with packaging\build_exe.bat (Windows).
# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent

datas = [
    (str(ROOT / "app.py"), "."),
    (str(ROOT / "data" / "demo_emails" / "demo_emails.json"), "data/demo_emails"),
    (str(ROOT / ".env.example"), "."),
]
binaries = []
hiddenimports = ["config"] + collect_submodules("backend") + collect_submodules("frontend")

for pkg in ("streamlit", "plotly", "pydantic_settings", "rank_bm25", "tzdata", "googleapiclient",
            "google_auth_oauthlib", "apscheduler"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h
for pkg in ("streamlit", "pandas", "numpy", "pyarrow", "altair", "plotly", "pydantic", "pydantic_settings",
            "google-api-python-client", "APScheduler"):
    try:
        datas += copy_metadata(pkg)
    except Exception:
        pass

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    # ChromaDB and torch are left out to keep the app small and reliable; MailMind falls back to
    # its in-memory vector index (rebuilt from the database on start) and the hashing embedder.
    excludes=["chromadb", "torch", "sentence_transformers", "onnxruntime", "tensorflow", "matplotlib", "IPython",
              "pytest", "tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="MailMindAI",
    console=True,  # the console window shows the URL; closing it stops the app
    upx=False,
    icon=None,
)
