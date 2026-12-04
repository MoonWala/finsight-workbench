"""Include third-party notices alongside the frozen desktop executable."""

import argparse
import sys
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from shutil import copy2


PYTHON_PACKAGES = (
    "altgraph", "annotated-doc", "annotated-types", "anyio", "bottle", "certifi", "cffi", "charset-normalizer",
    "click", "clr-loader", "colorama", "cryptography", "duckdb", "et-xmlfile", "fastapi", "h11", "idna",
    "openpyxl", "opentelemetry-api", "packaging", "pdfminer.six", "pdfplumber", "pillow", "proxy-tools",
    "pycparser", "pydantic", "pydantic-core", "pyinstaller", "pyinstaller-hooks-contrib", "pypdfium2",
    "pythonnet", "pywebview", "setuptools", "starlette", "typing-extensions", "typing-inspection", "uvicorn",
)
JS_PACKAGES = ("echarts", "react", "react-dom", "scheduler", "tslib", "zrender")
PREFIXES = ("license", "licence", "copying", "notice", "authors", "copyright")


def collect(output, frontend, nsis):
    output = output / "third-party-notices"
    output.mkdir(parents=True, exist_ok=True)
    index = []
    python = Path(sys.base_prefix) / "LICENSE.txt"
    if python.is_file():
        copy2(python, output / "Python-LICENSE.txt")

    for name in PYTHON_PACKAGES:
        try:
            package = distribution(name)
        except PackageNotFoundError:
            continue
        index.append(f"{name} {package.version}")
        for filename in package.files or ():
            if filename.is_absolute() or ".." in filename.parts:
                continue
            if filename.name.lower().startswith(PREFIXES) or any(
                part.lower() in {"licenses", "build_licenses"} for part in filename.parts
            ):
                source = package.locate_file(filename)
                if source.is_file():
                    destination = output / name / filename
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    copy2(source, destination)

    store = frontend / "node_modules/.pnpm"
    for name in JS_PACKAGES:
        for folder in store.glob(f"{name}@*/node_modules/{name}"):
            for source in folder.iterdir():
                if source.is_file() and source.name.lower().startswith(PREFIXES):
                    target = output / name
                    target.mkdir(exist_ok=True)
                    copy2(source, target / source.name)
    for root in (nsis.parent, nsis.parent.parent / "Docs"):
        if root.is_dir():
            for source in root.iterdir():
                if source.is_file() and source.name.lower().startswith(PREFIXES):
                    copy2(source, output / f"NSIS-{source.name}")

    (output / "components.txt").write_text(
        "FinSight Workbench third-party components\n\n"
        + "\n".join(index + list(JS_PACKAGES) + ["CPython", "NSIS"]) + "\n", encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("frontend", type=Path)
    parser.add_argument("nsis", type=Path)
    args = parser.parse_args()
    collect(args.output, args.frontend, args.nsis)
