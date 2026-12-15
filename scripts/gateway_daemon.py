"""Run the isolated opaque gateway daemon on a Unix socket.

The daemon (outside the local network namespace) owns the only network
transport.  The local application process talks to it with zero-argument IPC.
"""
from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.inference.catalog import GatewayConfig
from src.inference.gateway import OpaqueGateway
from src.inference.ipc import GatewayIPCServer
from src.inference.test_receiver import LocalTestReceiver


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--socket", required=True)
    parser.add_argument("--run-id", default="daemon")
    args = parser.parse_args()

    cfg = GatewayConfig.load(args.config)
    gateway = OpaqueGateway(args.config, run_id=args.run_id)
    receiver = None
    if cfg.mode == "test":
        parts = urlsplit(cfg.url)
        port = parts.port or 8765
        try:
            receiver = LocalTestReceiver([gateway.package.load_test_response()],
                                         port=port).start()
        except OSError:
            receiver = None
    server = GatewayIPCServer(args.socket, gateway).start()
    print(json.dumps({"status": "listening", "socket": str(args.socket),
                      "mode": cfg.mode, "package": gateway.package.package_id,
                      "version": gateway.package.version}, ensure_ascii=False), flush=True)
    stop = {"flag": False}

    def _stop(*_a):
        stop["flag"] = True
        server.stop()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        while not stop["flag"]:
            time.sleep(0.2)
    finally:
        if receiver is not None:
            receiver.stop()
        server.stop()


if __name__ == "__main__":
    main()
