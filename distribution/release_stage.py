"""Run the same current-user deployment for a normal or isolated setup."""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from deploy import SOLO, deploy

if __name__ == "__main__":
    if sys.argv[1:] == ["install"]:
        root = Path(os.environ["LOCALAPPDATA"]) / "EchoIME-Solo-r168"
    elif sys.argv[1:] == ["verify"]:
        root = HERE / "测试 用户"
    else:
        raise ValueError("Unexpected setup arguments")
    payload = HERE / "payload"
    deploy(payload, root, "install", SOLO)

