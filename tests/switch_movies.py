"""Run inside a graphical session. Use private state and two tiny generated movies."""
import os
from pathlib import Path
import struct
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def swf(color):
    # A 100 × 100 pixel stage in twips, one frame and one SetBackgroundColor tag.
    rect = "01100" + "".join(format(n, "012b") for n in (0, 2000, 0, 2000))
    rect += "0" * (-len(rect) % 8)
    body = int(rect, 2).to_bytes(len(rect) // 8, "big") + struct.pack("<HHH", 12 << 8, 1, (9 << 6) | 3)
    body += bytes(color) + struct.pack("<HH", 1 << 6, 0)
    return b"FWS\x08" + struct.pack("<I", len(body) + 8) + body


def run(tmp):
    for name in ("DATA", "CACHE", "STATE", "CONFIG"):
        os.environ["XDG_" + name + "_HOME"] = str(tmp / name.lower())
    from flash_player import Gio, GLib, PlayerApp

    def wait(check):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            while GLib.MainContext.default().iteration(False):
                pass
            if check():
                return
            time.sleep(.01)
        raise TimeoutError("Movie or JavaScript result did not load")

    app = PlayerApp()
    app.set_application_id("io.github.zalimannard.FlashPlayer.Test")
    app.register(None)
    app.activate()
    win = app.get_active_window()
    for name, color in [("First", (240, 20, 20)), ("Second", (20, 20, 240))]:
        file = tmp / (name + ".swf")
        file.write_bytes(swf(color))
        app.open([Gio.File.new_for_path(str(file))], "")
        wait(lambda: win.ready)
        result = []
        def check_viewport(view, pending):
            result.append(view.evaluate_javascript_finish(pending).to_boolean())
        win.view.evaluate_javascript("innerWidth > 0 && innerHeight > 0 && stage.metadata.width === 100",
                                     -1, None, None, None, check_viewport)
        wait(lambda: result)
        assert result == [True], "Movie loaded with an empty viewport"
        win.library()
    assert len(app.history.items) == 2
    win.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))
    print("Both movies rendered in the same window.")
