"""Reserve the listening port before loading the application's job store."""
from __future__ import annotations

import argparse
import errno
import socket
import sys

import uvicorn

HOST = '127.0.0.1'


def bind_listener(port):
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind((HOST, port))
        return listener
    except BaseException:
        listener.close()
        raise


def bind_available_port(start):
    for port in range(start, 65536):
        try:
            return port, bind_listener(port)
        except OSError as error:
            if error.errno not in {errno.EADDRINUSE, errno.EACCES, 10048, 10013}:
                raise
    raise OSError('没有可用的本机端口。')


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8768)
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error('--port 需要为 1～65535 的整数')
    try:
        port, listener = bind_available_port(args.port)
    except OSError as error:
        print(f'无法启动工作台：{error}', file=sys.stderr, flush=True)
        return 1
    address = f'http://{HOST}:{port}'
    # Keep this socket reserved throughout startup. A second launcher cannot
    # load Jobs or mark an active task interrupted before its bind fails.
    with listener:
        if port != args.port:
            print(f'端口 {args.port} 已占用，自动使用 {port}。', flush=True)
        print(f'PDMS IDF drawing platform: {address}\n'
              'Keep this window open. Press Ctrl+C to stop.', flush=True)
        configuration = uvicorn.Config('app.main:app', host=HOST, port=port, workers=1)
        server = uvicorn.Server(configuration)
        server.run(sockets=[listener])
        return 0 if server.started else 1
