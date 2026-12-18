"""Standalone uvicorn entrypoint for packaged desktop builds (PyInstaller)."""

from __future__ import annotations

import argparse
import uvicorn

from backend.main import app


def main() -> None:
    parser = argparse.ArgumentParser(description='Run Down4More FastAPI backend.')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args()
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == '__main__':
    main()
