"""Select the demo database inside Python before running a startup command."""

import os
import runpy
import sys

from .generator import DEMO_DATABASE


def main() -> None:
    arguments = sys.argv[1:]
    if not arguments or arguments[0] not in ("-m", "-c", "-"):
        raise SystemExit(
            "Uso: python -m tools.demo_data.launch [-m MODULO|-c CODIGO|-]"
        )
    mode = arguments[0]
    if mode != "-" and len(arguments) < 2:
        raise SystemExit(f"{mode} exige um argumento")

    # Do not rely on Bash passing an exported value to a Windows interpreter.
    # This precedes application imports and is inherited by Python subprocesses.
    os.environ["MONGODB_DB_NAME"] = DEMO_DATABASE
    if mode == "-m":
        sys.argv = arguments[1:]
        runpy.run_module(arguments[1], run_name="__main__", alter_sys=True)
    else:
        sys.argv = arguments if mode == "-" else ["-c", *arguments[2:]]
        source = sys.stdin.read() if mode == "-" else arguments[1]
        filename = "<stdin>" if mode == "-" else "<string>"
        namespace = {"__name__": "__main__", "__file__": filename}
        exec(compile(source, filename, "exec"), namespace)


if __name__ == "__main__":
    main()
