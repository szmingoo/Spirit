"""Compatibility entry point for the FastAPI application."""

from __future__ import annotations

import argparse
import os

import uvicorn

from .main import app, seed_database


def main() -> None:
    parser = argparse.ArgumentParser(description="Spirit AI Company FastAPI announcement board")
    parser.add_argument("--init-db", action="store_true", help="create tables and seed announcements/messages")
    parser.add_argument("--host", default=os.environ.get("SPIRIT_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "4173")))
    args = parser.parse_args()
    if args.init_db:
        seed_database()
        print("PostgreSQL schema and seed data are ready.")
        return
    uvicorn.run("webapp.main:app", host=args.host, port=args.port, reload=False)


if __name__ == "__main__":
    main()

