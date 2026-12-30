"""Inspect our local Solo build without extracting or executing the archive.

Checks artifact consistency and notice presence only. This is not a release approval.
"""

import argparse
import hashlib
import json
from email.parser import BytesHeaderParser
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
BASE = "Echo-Solo-Setup/files/"
APP = BASE + "payload/"
SITE = "runtime/Lib/site-packages/"


def required(condition, message):
    if not condition:
        raise ValueError(message)


def check_paths(paths):
    folded = set()
    for path in paths:
        required(path.casefold() not in folded, "duplicate package entry")
        folded.add(path.casefold())
        required(
            path.startswith("Echo-Solo-Setup/")
            and not any(x in path for x in ("\\", ":"))
            and not {"..", ".", ""}.intersection(path.split("/")),
            "unexpected package path",
        )
        if path.lower().endswith(
            (
                ".db",
                ".sqlite",
                ".sqlite3",
                ".db-wal",
                ".db-shm",
                ".log",
                ".jsonl",
                ".pyc",
                ".dmp",
            )
        ):
            required(
                path == APP + "dictionary/base_dict/solo.db",
                "unexpected data or log file",
            )


def check_wrapper(paths, installer):
    allowed = {"Echo-Solo-Setup/Echo.cmd", "Echo-Solo-Setup/使用说明.txt"}
    allowed.update(BASE + rel for rel in installer)
    required(
        {p for p in paths if not p.startswith(APP)} == allowed,
        "unexpected installer contents",
    )


def check_versions(requirements, metadata):
    expected = dict(
        line.split("==") for line in requirements.splitlines() if line.strip()
    )
    required(len(expected) == len(metadata), "dependency count mismatch")
    for name, version in expected.items():
        required(metadata.get(name) == version, "dependency mismatch: " + name)
    return expected


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


# Reviewed ordinary (non-instrumented) builds. Never derive pins from a ZIP.
PREVIEW_VERSION = "0.9.2"
PREVIEW = {
    "x64": "6EEB2A4709C987793F1D02D7155DF1408A7F71E3FE66FACA6E3D17F1D63E187A",
    "x86": "06C3BCD454AF207A8A89D5B3FE6B9C49DB3B2AD6B6D24AD00845C2C8E2599BD5",
}


def preview_script():
    script = (ROOT / "native/setup.ps1").read_bytes()
    replacements = {
        "$version=Join-Path $root '0.9.0'": f"$version=Join-Path $root '{PREVIEW_VERSION}'",
        "[switch]$FreshOnly)": "[switch]$FreshOnly)\n$FreshOnly=$true",
    }
    for arch, pin in PREVIEW.items():
        old = file_hash(ROOT / "native/bin" / arch / "EchoTIP.dll").upper()
        replacements[f"{arch}='{old}'"] = f"{arch}='{pin}'"
    for old, new in replacements.items():
        required(script.count(old.encode()) == 1, "review native setup template")
        script = script.replace(old.encode(), new.encode())
    return script


def verify_preview(arch, data):
    required(
        hashlib.sha256(data).hexdigest().upper() == PREVIEW[arch],
        "unreviewed preview DLL: " + arch,
    )


def declared_notices(rel, headers, contents):
    folder = rel.removesuffix("METADATA")
    files = []
    for name in headers.get_all("License-File", []):
        required(
            name
            and not set(name.split("/")).intersection({"", ".", ".."})
            and not any(c in name for c in ("\\", ":")),
            "invalid license path",
        )
        path = folder + "licenses/" + name
        required(path in contents, "missing declared license: " + path)
        files.append(path)
    return files


def check_runtime(contents, read, manifest, extra_notices=()):
    metadata = {}
    declared = []
    for rel in sorted(contents):
        if not (rel.startswith(SITE) and rel.endswith(".dist-info/METADATA")):
            continue
        headers = BytesHeaderParser().parsebytes(read(rel))
        name = headers["Name"].lower()
        required(name not in metadata, "duplicate dependency")
        metadata[name] = headers["Version"]
        declared.extend(declared_notices(rel, headers, contents))
    requirements = read("requirements-dual.txt").decode()
    required(
        requirements.splitlines()
        == (ROOT / "requirements-dual.txt").read_text("utf8").splitlines(),
        "unexpected version list",
    )
    versions = check_versions(requirements, metadata)
    notices = [
        "runtime/LICENSE.txt",
        "runtime/tcl/tk8.6/license.terms",
        *extra_notices,
        *declared,
        "NOTICE-water.txt",
        "Apache-2.0.txt",
        SITE + "onnxruntime/LICENSE",
        SITE + "onnxruntime/ThirdPartyNotices.txt",
    ]
    for name, version in versions.items():
        if name == "onnxruntime":
            continue
        folder = SITE + name + "-" + version + ".dist-info/"
        docs = sorted(
            p
            for p in contents
            if p.startswith(folder) and Path(p).name.lower().startswith("license")
        )
        required(docs, "missing license file: " + name)
        notices.extend(docs)
    notices = sorted(set(notices))
    for name in notices:
        required(read(name).strip(), "empty notice: " + name)
    required(
        read("NOTICE-water.txt")
        == (ROOT / "distribution/NOTICE-water.txt").read_bytes(),
        "model notice mismatch",
    )
    sums = (ROOT / "lab/SHA256SUMS").read_text("utf8").splitlines()
    expected = {
        ".venv/models/" + name: digest
        for digest, name in map(str.split, sums)
        if name.startswith("rerank-6x256.")
    }
    required(
        len(expected) == 3
        and {k for k in contents if k.startswith(".venv/models/")} == set(expected),
        "unexpected model set",
    )
    for name, digest in expected.items():
        required(manifest.get(name) == digest, "model mismatch: " + name)
    return versions, notices, expected


def compare(archive, reference, prefix):
    # Include launchers, deploy.py and the manifest itself, not just its entries.
    sources = {
        prefix + path.relative_to(reference).as_posix(): path
        for path in reference.rglob("*")
        if path.is_file()
    }
    names = archive.namelist()
    required(len(names) == len(set(names)), "duplicate ZIP entry")
    required(set(names) == sources.keys(), "ZIP differs from local build file list")
    for name, source in sources.items():
        info = archive.getinfo(name)
        required(info.file_size == source.stat().st_size, "size mismatch: " + name)
        with archive.open(info) as stream:
            required(
                hashlib.file_digest(stream, "sha256").hexdigest() == file_hash(source),
                "file mismatch: " + name,
            )


def extract_checked(package, destination, reference):
    with ZipFile(package) as archive:
        compare(archive, reference, destination.name + "/")
        print("PASS local file comparison", len(archive.infolist()), flush=True)
        archive.extractall(destination.parent)


def audit(package, *, preview=False):
    with ZipFile(package) as archive:
        paths = archive.namelist()
        check_paths(paths)
        contents = {name[len(APP) :] for name in paths if name.startswith(APP)}

        def read(rel):
            required(rel in contents, "missing " + rel)
            return archive.read(APP + rel)

        manifest = json.loads(read("Solo.manifest"))
        required(
            set(manifest) == contents - {"Solo.manifest"}, "manifest list mismatch"
        )
        for name, digest in manifest.items():
            with archive.open(APP + name) as src:
                required(
                    hashlib.file_digest(src, "sha256").hexdigest() == digest,
                    "payload mismatch: " + name,
                )
        installer = (
            "setup_ui.py",
            "deploy.py",
            "native/setup.ps1",
            "native/bin/x86/EchoTIP.dll",
            "native/bin/x64/EchoTIP.dll",
        )
        check_wrapper(paths, installer)
        required(
            archive.read("Echo-Solo-Setup/使用说明.txt")
            == (ROOT / "distribution/SETUP-SOLO.txt").read_bytes(),
            "setup guide mismatch",
        )
        required(
            hashlib.sha256(archive.read("Echo-Solo-Setup/Echo.cmd")).hexdigest()
            == "c94c4d0e82cab9347dd0026464a36c1d82ba471ba67a24de4bab85f8ee2aa71e",
            "review launcher change",
        )
        for rel in installer:
            if preview and rel.startswith("native/"):
                data = archive.read(BASE + rel)
                if rel == "native/setup.ps1":
                    required(data == preview_script(), "preview setup mismatch")
                else:
                    verify_preview(Path(rel).parent.name, data)
                continue
            src = (
                ROOT / rel if rel.startswith("native/") else ROOT / "distribution" / rel
            )
            required(
                hashlib.sha256(archive.read(BASE + rel)).hexdigest() == file_hash(src),
                "installer source mismatch: " + rel,
            )
        versions, notices, expected = check_runtime(
            contents, read, manifest, ["Rime-Ice-LICENSE.txt"]
        )
        # Use the pinned builder constants, never download during inspection.
        import sys

        sys.path.insert(0, str(ROOT))
        try:
            from lab.build_solo import FILES, REV
        finally:
            sys.path.pop(0)
        sources = read("Sources.txt").decode().splitlines()
        required(
            "https://github.com/iDvel/rime-ice/tree/" + REV in sources,
            "dictionary revision mismatch",
        )
        for rel, digest in FILES.items():
            required(digest + "  " + rel in sources, "dictionary source mismatch")
        required(
            manifest["Rime-Ice-LICENSE.txt"] == FILES["LICENSE"].lower(),
            "dictionary license mismatch",
        )
        return {
            "archive": package.name,
            "native_version": PREVIEW_VERSION if preview else "0.9.0",
            "sha256": file_hash(package),
            "files": len(paths),
            "payload_verified": len(manifest),
            "dictionary_revision": REV,
            "dependencies": versions,
            "model_files": expected,
            "notice_files": notices,
            "pending_review": [
                "Echo license",
                "runtime redistribution terms",
                "dictionary and model attribution",
                "fresh Windows installation",
            ],
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            audit(args.archive, preview=args.preview), ensure_ascii=False, indent=2
        )
    )
