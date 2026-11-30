# SPDX-License-Identifier: GPL-2.0-or-later
"""Import a corpus with isolated scenes and report errors separately from unsupported assets."""

import argparse
from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source import import_max


class AuditOperator:
    def report(self, _levels, _message):
        pass


def audit(paths, all_skipped=False):
    failures = []
    object_types = Counter()
    unsupported_types = Counter()
    skipped_examples = {}
    empty = []
    for path in paths:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with redirect_stdout(StringIO()):
            status = import_max.load(AuditOperator(), bpy.context, filepath=str(path), use_collection=True)
        object_types.update(obj.type for obj in bpy.context.scene.objects)
        report = bpy.data.texts.get("MAX Import Report")
        lines = report.as_string().splitlines() if report else ()
        errors = []
        for line in lines:
            if "import error:" in line.casefold() or (
                line.startswith(f"{path}:") and "asset paths could not be read" not in line
            ):
                errors.append(line)
            if ": Skipped " in line and line.endswith("no supported object data or disabled by import options."):
                asset_type = line.split(": Skipped ", 1)[1].partition(":")[0]
                unsupported_types[asset_type] += 1
                skipped_examples.setdefault(asset_type, path.name)
        if errors:
            failures.append((path, errors))
        elif status == {'CANCELLED'}:
            empty.append(path)

    print(f"Files: {len(paths)}, failed: {len(failures)}, no supported objects: {len(empty)}")
    for path in empty:
        print(f"No supported objects: {path}")
    print("Objects:", dict(sorted(object_types.items())))
    print("Skipped types:", unsupported_types.most_common(None if all_skipped else 15))
    if all_skipped:
        print("Skipped type examples:", skipped_examples)
    for path, errors in failures:
        print(f"ERROR {path}: {len(errors)}")
        for line in errors[:4]:
            print(line)
    if failures:
        raise RuntimeError(f"{len(failures)} files had import errors")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", metavar="PATH", type=Path, nargs="+")
    parser.add_argument("--all-skipped", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else ())
    paths = set()
    for path in args.paths:
        if not path.exists():
            parser.error(f"Fixture path does not exist: {path}")
        paths.update(path.rglob("*.max") if path.is_dir() else (path,))
    if not paths:
        parser.error("No MAX fixtures found")
    audit(sorted(path.resolve() for path in paths), args.all_skipped)
