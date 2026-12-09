"""The exit's fixture server (10, 18.3, file 4): `keyed.fixture.test`, `plain.fixture.test`.

Started by 10's acceptance file in a container of the exit's image, on the network `mc-fixture`
whose only other member is the exit, as `python3 /fixtures/exit_fixture_server.py --cert C --key K`.
It answers every request, on 443 over TLS and on 80 in the clear, with the SHA-256 of the
`Authorization` header it received, in hexadecimal, or `none`; never with the header itself.
Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Answer(BaseHTTPRequestHandler):
    def _answer(self) -> None:
        header = self.headers.get("Authorization")
        body = (hashlib.sha256(header.encode()).hexdigest() if header else "none").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PUT = _answer  # noqa: N815 (the library's names)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 (the library's name)
        return


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cert", required=True)
    parser.add_argument("--key", required=True)
    options = parser.parse_args()
    plain = ThreadingHTTPServer(("0.0.0.0", 80), Answer)
    threading.Thread(target=plain.serve_forever, daemon=True).start()
    secure = ThreadingHTTPServer(("0.0.0.0", 443), Answer)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(options.cert, options.key)
    secure.socket = context.wrap_socket(secure.socket, server_side=True)
    secure.serve_forever()


if __name__ == "__main__":
    main()
