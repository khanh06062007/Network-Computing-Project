"""Chạy server: `python -m ogk.server [--host 0.0.0.0] [--port 8443] [--tls-dir certs] [--no-tls]`."""
import argparse
import ssl
from pathlib import Path

import uvicorn


def _tls12_min(config, default_factory) -> ssl.SSLContext:
    ctx = default_factory()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2  # đặt rõ, không dựa vào mặc định của Python/OpenSSL
    return ctx


def make_config(app, host: str = "0.0.0.0", port: int = 8443, tls_dir: str | None = "certs") -> uvicorn.Config:
    tls = {}
    if tls_dir:
        d = Path(tls_dir)
        tls = {"ssl_certfile": str(d / "server.pem"), "ssl_keyfile": str(d / "server.key"),
               "ssl_context_factory": _tls12_min}
    return uvicorn.Config(app, host=host, port=port, **tls)


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="python -m ogk.server")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8443)
    p.add_argument("--tls-dir", default="certs", help="thư mục chứa server.pem/server.key (scripts/gen_tls.py)")
    p.add_argument("--no-tls", action="store_true", help="chạy HTTP thường (chỉ để thử cục bộ)")
    a = p.parse_args(argv)
    from ogk.server.main import make_app

    uvicorn.Server(make_config(make_app(), a.host, a.port, None if a.no_tls else a.tls_dir)).run()


if __name__ == "__main__":
    main()
