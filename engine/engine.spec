# PyInstaller spec for the Suflyor engine sidecar.
# Console mode on purpose: the shell reads READY from stdout and signals
# SHUTDOWN/EOF through stdin; the Tauri shell plugin hides the console window.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

engine_dir = Path(SPECPATH)  # noqa: F821  (SPECPATH is injected by PyInstaller)

a = Analysis(  # noqa: F821
    [str(engine_dir / "suflyor_engine" / "__main__.py")],
    pathex=[str(engine_dir)],
    hiddenimports=[
        # imported lazily inside functions
        "pyaudiowpatch",
        "soxr",
        "comtypes",
        "pycaw.pycaw",
        "pycaw.constants",
        "pypdfium2",
        "PIL.Image",
        "PIL.ImageOps",
        "PIL.ImageGrab",
        # the Claude SDK is imported in a worker thread, after READY
        "anthropic",
        # its HTTP library is httpx2, not httpx; truststore gives it the Windows
        # certificate store
        "httpx2",
        "httpcore2",
        "truststore",
        # keyring picks its backend through entry points, invisible to the analysis
        "keyring.backends.Windows",
        "httpx",
    ],
    # CA bundle for wss:// (STT streams) and https:// (key checks, Gladia init)
    datas=collect_data_files("certifi") + collect_data_files("anthropic"),
    # Pillow's AVIF codec is 8 MB; files are opened as PNG or JPEG only
    # (adapters/files/parse.py), and its plugin copes with the module missing.
    excludes=["PIL._avif"],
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
