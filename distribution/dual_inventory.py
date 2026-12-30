"""Compare the dual ZIP to an independent local build without launching the ZIP."""

import argparse
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from build import ROOT, build
from deploy import MARK
from solo_inventory import PREVIEW_VERSION, check_runtime, compare, file_hash

BASE = "Echo-Preview/"
APP = BASE + "payload/"


def audit_archive(archive, *, preview=False):
    with TemporaryDirectory() as tmp:
        reference = Path(tmp)
        sys.path.insert(0, str(ROOT))
        try:
            with redirect_stdout(sys.stderr):
                build(reference, preview=preview)
        finally:
            sys.path.pop(0)
        compare(archive, reference, BASE)

    def read(rel):
        return archive.read(APP + rel)

    manifest = json.loads(read(MARK))
    versions, notices, models = check_runtime(
        set(manifest), read, manifest, ["THIRD_PARTY.md"]
    )
    return {
        "native_version": PREVIEW_VERSION if preview else "0.9.0",
        "files": len(archive.infolist()),
        "payload_verified": len(manifest),
        "dependencies": versions,
        "model_files": models,
        "notice_files": notices,
        "pending_review": [
            "Echo license and Cassotis integration",
            "runtime redistribution terms",
            "model attribution",
            "fresh Windows installation",
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    with ZipFile(args.archive) as z:
        report = audit_archive(z, preview=args.preview)
    report.update(archive=args.archive.name, sha256=file_hash(args.archive))
    print(json.dumps(report, ensure_ascii=False, indent=2))
