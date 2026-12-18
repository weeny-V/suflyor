# PyInstaller spec for the Suflyor engine sidecar.
# Console mode on purpose: the shell reads READY from stdout and signals
# SHUTDOWN/EOF through stdin; the Tauri shell plugin hides the console window.
from pathlib import Path

engine_dir = Path(SPECPATH)  # noqa: F821  (SPECPATH is injected by PyInstaller)

a = Analysis(  # noqa: F821
    [str(engine_dir / "suflyor_engine" / "__main__.py")],
    pathex=[str(engine_dir)],
    # imported lazily inside functions
    hiddenimports=["pyaudiowpatch", "soxr", "comtypes", "pycaw.pycaw", "pycaw.constants"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="engine",
    console=True,
    upx=False,
)
