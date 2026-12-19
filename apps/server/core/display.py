from .inspection import SetupError


def launch(box, port, lifetime, log):
    if port in {5900, 6080}:
        raise SetupError("Choose another app port. Ports 5900 and 6080 are reserved for the display.")
    log("Starting the private Chromium preview.")

    def run(command, *, background=False):
        box.commands.run(
            command,
            user="viewer",
            background=background,
            timeout=lifetime if background else 15,
            envs={"DISPLAY": ":99", "HOME": "/home/viewer"},
            retain_output=False,
        )

    run("Xvfb :99 -screen 0 1280x800x24 -nolisten tcp", background=True)
    run("for i in $(seq 1 30); do xdpyinfo >/dev/null 2>&1 && exit 0; sleep .25; done; exit 1")
    run(
        "x11vnc -display :99 -localhost -forever -shared -nopw -rfbport 5900 -nosel -noxdamage",
        background=True,
    )
    run("websockify 0.0.0.0:6080 127.0.0.1:5900", background=True)
    run(
        "chromium --no-first-run --disable-dev-shm-usage --disable-gpu --disable-sync "
        "--user-data-dir=/home/viewer/profile --window-size=1280,800 --window-position=0,0 "
        f"--app=http://127.0.0.1:{port}/",
        background=True,
    )
    run(
        "for i in $(seq 1 35); do "
        "xwininfo -root -tree | grep -qi chromium && "
        "python3 -c 'import socket; [socket.create_connection((\"127.0.0.1\",p),1).close() for p in (5900,6080)]' "
        "&& exit 0; sleep .25; done; exit 1"
    )
    log("Private display ready.")
