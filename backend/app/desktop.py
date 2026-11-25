"""Run the local desktop server for the lifetime of the native window."""
import os
from pathlib import Path
import sys
from threading import Thread

import uvicorn

from app.launcher import HOST, bind_available_port
from app.services.desktop_configuration import CONFIGURATION_FILENAME


class DesktopServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            print(f'PDMS_ISO_PORT={self.config.port}', flush=True)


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
            # A raw read avoids holding the buffered stdin lock at interpreter exit.
            try:
                os.read(sys.stdin.fileno(), 1)
            except OSError:
                pass
            server.should_exit = True

        Thread(target=stop_when_window_closes, daemon=True).start()
        server.run(sockets=[listener])
        return 0 if server.started else 1


if __name__ == '__main__':
    sys.exit(main())
