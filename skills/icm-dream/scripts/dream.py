#!/usr/bin/env python3
import argparse
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dreamlib.core import DreamError

MODULES = ("readcmd", "sources", "similar", "plan", "apply", "report", "cover", "sweep")


def load_modules():
    loaded, missing = [], []
    for name in MODULES:
        try:
            module = importlib.import_module(f"dreamlib.{name}")
        except ImportError as error:
            missing.append(f"{name} ({error})")
            if getattr(error, "name", None) != f"dreamlib.{name}":
                print(f"warning: dreamlib.{name} failed to load: {error}", file=sys.stderr)
            continue
        if hasattr(module, "register"):
            loaded.append(module)
    return loaded, missing


def build_parser():
    modules, missing = load_modules()
    epilog = "unavailable modules: " + "; ".join(missing) if missing else None
    parser = argparse.ArgumentParser(description="Read ICM memories and apply a reviewed plan", epilog=epilog)
    commands = parser.add_subparsers(dest="command", required=True)
    for module in modules:
        module.register(commands)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        code = args.run(args)
    except DreamError as error:
        print(f"error: {error}", file=sys.stderr)
        return getattr(error, "code", 1)
    return code if isinstance(code, int) else 0


if __name__ == "__main__":
    sys.exit(main())
