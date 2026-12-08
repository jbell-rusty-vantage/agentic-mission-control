"""Serve only the retained Session 2 wide-map loopback model after a chat change."""

import argparse
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

from tools.fixtures.graph.graph_map_fixture import MapGateway
from tools.fixtures.graph.graph_session import ROOT

RUN = "61c3ab54-8f51-5b55-8040-2d2ae69a41af"
PROJECT = "3d0c8fe2-953b-4a7f-be21-96f956aec77a"

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", choices=[RUN], required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    marker = ROOT / "deployments/local/.generated/disposable-project"
    if marker.read_text().strip() != PROJECT:
        raise RuntimeError("Unexpected disposable installation")
    if json.loads((args.out / "map-wide" / RUN / "submit.json").read_bytes())["run_id"] != RUN:
        raise RuntimeError("Original retained submission required")
    with ThreadingHTTPServer(("127.0.0.1", 18925), MapGateway) as server:
        server.case = "map-wide"
        server.arm = "positive"
        server.started = threading.Event()
        server.release = threading.Event()
        server.serve_forever()
