"""Run the local desktop server for the lifetime of the native window."""
import os
from pathlib import Path
import sys
from threading import Thread
from time import sleep

import uvicorn

from app.launcher import HOST, bind_available_port
from app.services.desktop_configuration import CONFIGURATION_FILENAME


class DesktopServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            print(f'PDMS_ISO_PORT={self.config.port}', flush=True)


def wait_for_window_close():
    descriptor = sys.stdin.fileno()
    if os.name != 'nt':
        os.read(descriptor, 1)
        return

    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    handle = msvcrt.get_osfhandle(descriptor)
    file_type = kernel.GetFileType
    file_type.argtypes = [wintypes.HANDLE]
    file_type.restype = wintypes.DWORD
    if file_type(handle) != 3:  # FILE_TYPE_PIPE
        os.read(descriptor, 1)
        return

    # An outstanding read on the synchronous desktop pipe blocks NumPy's
    # native import. Inspect the pipe for data or EOF without issuing a read.
    peek = kernel.PeekNamedPipe
    peek.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                     ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    peek.restype = wintypes.BOOL
    available = wintypes.DWORD()
    while peek(handle, None, 0, None, ctypes.byref(available), None) and not available.value:
        sleep(.2)


def main():
    port, listener = bind_available_port(48768)
    with listener:
        from app.main import create_app

        seed = Path(__file__).resolve().parents[2] / CONFIGURATION_FILENAME
        app = create_app(initial_configuration=seed if seed.is_file() else None)
        server = DesktopServer(uvicorn.Config(
            app, host=HOST, port=port, workers=1,
            access_log=False, timeout_graceful_shutdown=4,
        ))

        def stop_when_window_closes():
            try:
                wait_for_window_close()
            except OSError:
                pass
            server.should_exit = True

        Thread(target=stop_when_window_closes, daemon=True).start()
        server.run(sockets=[listener])
        return 0 if server.started else 1


if __name__ == '__main__':
    sys.exit(main())
