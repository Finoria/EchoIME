"""Stage the self-contained Windows x64 release from the Solo allowlist."""
import argparse
import json
import sys
from pathlib import Path

from build import HERE, ROOT, copy
from deploy import SOLO, digest, listing, verify
from portable import build
from solo_inventory import check_runtime

PINS = {
    "x64": "2C995F5590AB889120D660AE7531F08D5D33E92AF5DF00AF7423EF636CE24FB9",
    "x86": "EA375CCCC858F6FDC9110FD78A140A196E81BAA7A834E09AAB6FFEAA0F97EFE4",
}
TAG = "r168-beta.1"
EXE = "EchoIME-" + TAG + "-Windows-x64-Setup.exe"


def stage(out, crt, nsis):
    from lab.build_solo import DATA, FILES

    out.mkdir(parents=True)
    app = out / "payload"
    build(app)
    for name in ("release_home.py", "component_status.py"):
        copy(HERE / name, app / name)
    for name in ("release_stage.py", "deploy.py", "release.nsi"):
        copy(HERE / name, out / name)
    for name in ("LICENSE", "PRIVACY.md"):
        copy(ROOT / name, app / name)
    copy(HERE / "RELEASE.txt", app / "使用说明.txt")
    for name in ("msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        copy(crt / name, app / "runtime" / name)
    for name in ("expat", "libffi", "openssl", "tcl", "xz", "zlib"):
        copy(HERE / "licenses" / (name + ".txt"), app / "licenses" / (name + ".txt"))
    copy(nsis / "COPYING", app / "licenses/nsis.txt")
    for key, pin in FILES.items():
        path = DATA / Path(key).name
        if digest(path).upper() != pin:
            raise ValueError(key)
        copy(path, app / "dictionary/source" / key)
    script = (ROOT / "native/setup.ps1").read_text("utf8")
    if script.count("$soloRelease=$false") != 1:
        raise ValueError("review setup template")
    for arch, pin in PINS.items():
        dll = ROOT / "native/diagnostics/focus" / arch / "EchoTIP.dll"
        if digest(dll).upper() != pin or f"{arch}='{pin}'" not in script:
            raise ValueError(arch)
        copy(dll, app / "native/bin" / arch / "EchoTIP.dll")
    (app / "native/setup.ps1").write_text(
        script.replace("$soloRelease=$false", "$soloRelease=$true"), encoding="ascii"
    )
    manifest = listing(app, SOLO)
    for name in manifest:
        p = Path(name)
        if p.suffix.lower() in {".db", ".log", ".jsonl", ".sqlite", ".key", ".pem",
                                ".pfx", ".lnk", ".pyc", ".bak", ".dmp", ".pth"} and name != "dictionary/base_dict/solo.db":
            raise ValueError(name)
        if "$" in name or len(name) > 170:
            raise ValueError(name)
        if p.suffix.lower() in {".py", ".ps1", ".cmd", ".md", ".txt", ".json", ".ini"}:
            data = (app / name).read_bytes().lower()
            if str(Path.home()).lower().encode() in data or str(ROOT).lower().encode() in data:
                raise ValueError("local path in " + name)
    (app / SOLO).write_text(json.dumps(manifest, sort_keys=True), encoding="ascii")
    verify(app, SOLO)
    versions, notices, models = check_runtime(
        set(manifest), lambda name: (app / name).read_bytes(), manifest,
        ["LICENSE", "Rime-Ice-LICENSE.txt"] + [s for s in manifest if s.startswith("licenses/")],
    )
    paths = [p.relative_to(app) for p in app.rglob("*")]
    lines = [f'Delete "$INSTDIR\\app\\{p}"' for p in paths if (app / p).is_file()]
    lines += [f'RMDir "$INSTDIR\\app\\{p}"' for p in sorted(paths, key=lambda x: -len(x.parts)) if (app / p).is_dir()]
    lines.append('RMDir "$INSTDIR\\app"')
    (out / "remove-files.nsh").write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    print(len(manifest), "verified files,", len(notices), "notices,", len(models), "model files", versions)
    print("Longest relative path", max(map(len, manifest)))
    print("Manifest SHA256", digest(app / SOLO))


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    parser = argparse.ArgumentParser()
    for arg in ("out", "crt", "nsis"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 12) or Path(sys.prefix).resolve() != ROOT / ".venv":
        raise RuntimeError("Use project Python 3.12")
    stage(args.out.resolve(), args.crt.resolve(), args.nsis.resolve())
