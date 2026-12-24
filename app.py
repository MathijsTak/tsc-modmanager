#!/usr/bin/env python3
"""Start the TSC Mod Manager local web GUI.

    python app.py                 # opens http://127.0.0.1:8765 in your browser
    python app.py --port 9000
    python app.py --no-browser    # just serve
    python app.py --data C:\\TSCMM # override data directory
    python app.py --fresh         # new timestamped data directory (Fresh Start)
    python app.py --fresh --data C:\\TSCMM # fresh directory under C:\\TSCMM
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import webbrowser


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Train Simulator Classic Mod Manager")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", choices=["127.0.0.1"], default="127.0.0.1")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--data", default="", help="Data directory (database, staging, backups)")
    parser.add_argument("--fresh", action="store_true", help="Start with a new timestamped data directory")
    args = parser.parse_args(argv)

    if args.fresh:
        from tscmod import config
        from tscmod.store import Store

        parent = os.path.abspath(args.data) if args.data else None
        try:
            fresh_dir = config.fresh_data_dir(parent=parent)
        except OSError as exc:
            print(f"Could not create the Fresh Start data directory: {exc}", file=sys.stderr)
            return 1
        os.environ["TSCMM_DATA"] = str(fresh_dir)
        os.environ["TSCMM_FRESH_LAUNCH"] = "1"
        bootstrap = Store(config.db_path())
        try:
            bootstrap.set_setting("fresh_start", "1")
        finally:
            bootstrap.close()
    elif args.data:
        os.environ["TSCMM_DATA"] = os.path.abspath(args.data)
    if not args.fresh:
        os.environ.pop("TSCMM_FRESH_LAUNCH", None)

    # Import after TSCMM_DATA is set so paths resolve correctly.
    from tscmod import config
    from tscmod.server import serve

    server = None
    port = args.port
    last_error: OSError | None = None
    for candidate in range(args.port, args.port + 20):
        try:
            server = serve(port=candidate, host=args.host)
            port = server.server_port
            break
        except OSError as exc:
            last_error = exc
            continue
    if server is None:
        print(f"Could not bind a port: {last_error}", file=sys.stderr)
        return 1

    url = f"http://{args.host}:{port}/"
    print("=" * 66)
    print("  TSC Mod Manager")
    print("=" * 66)
    print(f"  GUI:      {url}")
    print(f"  Data dir: {config.data_dir()}")
    print(f"  Database: {server.db_path}")
    print("  Press Ctrl+C to stop.")
    print("=" * 66)
    if not args.no_browser:
        def _open() -> None:
            time.sleep(0.5)
            try:
                webbrowser.open(url)
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("\nStopping…")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
