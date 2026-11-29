"""Private background Blender bridge. Invoked only by printable_runtime."""
import json
import os
from pathlib import Path
import sys
import time

import bpy
import addon_utils

port, ready_file, stop_file, session_file = sys.argv[sys.argv.index("--") + 1:]
addon_utils.enable("printable_blender", default_set=True, persistent=False)
import printable_blender as bridge

prefs = bpy.context.preferences.addons["printable_blender"].preferences
prefs.host = "127.0.0.1"
prefs.port = int(port)
bridge.handlers.handle_clear_scene({})
bpy.ops.wm.save_as_mainfile(filepath=session_file)
bridge._start_server()
for _ in range(100):
    if bridge._server_socket:
        try:
            if bridge._server_socket.getsockname()[1] == int(port):
                break
        except OSError:
            pass
    time.sleep(0.05)
else:
    raise RuntimeError("Printable bridge failed to bind")
Path(ready_file).write_text(json.dumps({"pid": os.getpid(), "port": int(port),
    "blender": bpy.app.version_string, "addon": bridge._ADDON_VERSION}), encoding="utf-8")
try:
    # Background Blender does not dispatch UI timers while a Python script runs.
    # Pump the pinned addon's queue on the Blender main thread.
    while not Path(stop_file).exists():
        bridge._process_commands()
        time.sleep(0.02)
finally:
    bridge._stop_server()
