import argparse
import json
import logging
import shutil
import sys
from pathlib import Path

from . import config, pipeline


def main():
    ap = argparse.ArgumentParser(prog="oracle")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="один цикл обновления")
    s = sub.add_parser("serve", help="локальный сервер")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    b = sub.add_parser("build", help="статический сайт для хостинга")
    b.add_argument("--out", default="site")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if args.cmd == "serve":
        import uvicorn
        uvicorn.run("oracle.server:app", host=args.host, port=args.port)
        return
    status = pipeline.run()
    print(json.dumps(status, ensure_ascii=False, indent=2))
    if args.cmd == "build":
        out = Path(args.out)
        shutil.copytree(config.ROOT / "web", out, dirs_exist_ok=True)
        (out / "data").mkdir(exist_ok=True)
        for name in ("forecast", "backtest", "news", "status"):
            shutil.copy(config.DATA_DIR / f"{name}.json", out / "data")
        for name in ("journal.jsonl", "outcomes.jsonl"):
            if (config.DATA_DIR / name).exists():
                shutil.copy(config.DATA_DIR / name, out / "data")
    elif not status["data"]:
        sys.exit(1)


main()
