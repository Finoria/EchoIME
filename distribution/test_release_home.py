"""Run in the release payload's interpreter, without changing registration."""
import sys
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

def check_packaged_window(path):
    if Path(sys.prefix) != path / "runtime":
        raise RuntimeError("Use the staged interpreter")
    sys.path.insert(0, str(path))
    import release_home as ui

    def wait():
        deadline = time.monotonic() + 20
        while home.busy:
            root.update()
            if time.monotonic() > deadline:
                raise TimeoutError()
            time.sleep(0.02)
        root.update_idletasks()

    root = tk.Tk()
    root.withdraw()
    with patch.object(ui.component_status, "probe", return_value="Fresh") as probe, \
            patch.object(ui, "native") as native, patch.object(ui, "launch") as launch, \
            patch.object(ui.messagebox, "askyesno", return_value=False) as ask:
        home = ui.Home(root)
        wait()
        assert home.system["text"] == "注册组件"
        home.system.invoke()
        ask.assert_called_once()
        native.assert_not_called()
        home.preview.invoke()
        wait()
        launch.assert_called_once_with("preview")
        for state in ("Unknown", "Conflict", "Shared"):
            probe.return_value = state
            home.refresh.invoke()
            wait()
            assert str(home.system["state"]) == ("normal" if state == "Shared" else "disabled")
            home.system.invoke()
            wait()
        assert launch.call_count == 2
        launch.assert_called_with("trial")
        with patch.object(ui, "owned", return_value=False):
            assert ui.remove_component()
        native.assert_not_called()
        with patch.object(ui, "owned", return_value=True), \
                patch.object(ui.messagebox, "askyesnocancel", return_value=False):
            assert ui.remove_component()
        native.assert_not_called()
        home.close()
    print("PASS launcher, preview, cancel, shared, conflict, unknown, uninstall retention")

if __name__ == "__main__":
    check_packaged_window(Path(sys.argv[1]).resolve())
