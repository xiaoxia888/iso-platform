import contextlib
import errno
from io import StringIO
from unittest import TestCase
from unittest.mock import patch, call

from app.launcher import bind_available_port, bind_listener, main


class LauncherTests(TestCase):
    def test_busy_ports_are_skipped_in_order(self):
        listener = bind_listener(0)
        self.addCleanup(listener.close)
        occupied = OSError(errno.EADDRINUSE, 'occupied')
        reserved = OSError(10013, 'reserved')
        with patch('app.launcher.bind_listener', side_effect=[occupied, reserved, listener]) as bind:
            port, chosen = bind_available_port(8768)
        self.assertEqual(port, 8770)
        self.assertIs(chosen, listener)
        self.assertEqual(bind.call_args_list, [call(8768), call(8769), call(8770)])

    def test_unexpected_socket_failure_is_reported(self):
        with patch('app.launcher.bind_listener', side_effect=OSError(errno.EMFILE, 'too many files')), \
                patch('app.launcher.uvicorn.Server') as server, contextlib.redirect_stderr(StringIO()):
            self.assertEqual(main([]), 1)
        server.assert_not_called()

    def test_listener_remains_exclusive_during_application_startup(self):
        listener = bind_listener(0)
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]

        def startup(*, sockets):
            self.assertEqual(sockets, [listener])
            with self.assertRaises(OSError):
                bind_listener(port)

        with patch('app.launcher.bind_available_port', return_value=(port, listener)), \
                patch('app.launcher.uvicorn.Server') as server, contextlib.redirect_stdout(StringIO()) as output:
            server.return_value.run.side_effect = startup
            server.return_value.started = True
            self.assertEqual(main([]), 0)
        self.assertEqual(listener.fileno(), -1)
        self.assertIn(f'http://127.0.0.1:{port}', output.getvalue())
