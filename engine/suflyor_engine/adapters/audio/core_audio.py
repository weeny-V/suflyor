"""The default output device as Windows Core Audio sees it right now.

PortAudio enumerates devices once per Pa_Initialize, and a live capture stream keeps
it initialized, so PortAudio cannot notice a new default device while capturing.
IMMDeviceEnumerator always reports the current one.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Any

# HRESULT_FROM_WIN32(ERROR_NOT_FOUND): there is no default output device at all
E_NOTFOUND = -2147023728  # 0x80070490 as a signed 32-bit value
PKEY_DEVICE_FRIENDLY_NAME = ("{a45c254e-df1c-4efd-8020-67d146a850e0}", 14)

# COM is initialized once in this thread and never torn down, so COM pointers
# (also those kept alive by tracebacks) are always released in a live apartment.
_executor: ThreadPoolExecutor | None = None


def _init_com() -> None:
    import comtypes  # pyright: ignore[reportMissingImports]

    comtypes.CoInitialize()


def _read_default_render_name() -> str | None:
    """Friendly name of the default render endpoint, None when there is none."""
    from _ctypes import COMError  # pyright: ignore[reportAttributeAccessIssue]

    import comtypes  # pyright: ignore[reportMissingImports]
    from pycaw.constants import (  # pyright: ignore[reportMissingImports]
        CLSID_MMDeviceEnumerator,
    )
    from pycaw.pycaw import (  # pyright: ignore[reportMissingImports]
        PROPERTYKEY,
        STGM,
        EDataFlow,
        ERole,
        IMMDeviceEnumerator,
    )

    # comtypes builds COM methods at runtime: the checker cannot see them
    enumerator: Any = comtypes.CoCreateInstance(
        CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, comtypes.CLSCTX_INPROC_SERVER
    )
    try:
        # eMultimedia: the role PortAudio uses for its default output device
        device = enumerator.GetDefaultAudioEndpoint(
            EDataFlow.eRender.value, ERole.eMultimedia.value
        )
    except COMError as e:
        if e.hresult == E_NOTFOUND:
            return None
        raise
    store = device.OpenPropertyStore(STGM.STGM_READ.value)
    key = PROPERTYKEY()
    key.fmtid = comtypes.GUID(PKEY_DEVICE_FRIENDLY_NAME[0])
    key.pid = PKEY_DEVICE_FRIENDLY_NAME[1]
    value = store.GetValue(key)
    try:
        return str(value.GetValue())
    finally:
        value.clear()


async def default_render_name() -> str | None:
    """Current default output device name (Windows only); None if there is none."""
    global _executor
    if _executor is None:
        _executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="core-audio", initializer=_init_com
        )
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_executor, _read_default_render_name)
