# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""python3 -m lampui                          the add-on, started by Home Assistant's Supervisor
python3 -m lampui --fixture snapshot.json     a preview on this computer: nothing is sent anywhere"""
import argparse
import json
import logging
import os
import pathlib
import sys

from aiohttp import web

from . import version
from .history import History
from .hub import FixtureHub, LiveHub
from .networks import Networks
from .picture import Picture
from .server import SHUTDOWN_S, make_app
from .store import Store

LOG = logging.getLogger("lampui")
DATA = pathlib.Path("/data")
USER = 1000


def drop_rights(folder):
    """The Supervisor starts the container as root. Keep a folder of our own, and go on as an ordinary user."""
    folder.mkdir(mode=0o700, exist_ok=True)
    if os.getuid() == 0:
        for path in (folder, *folder.iterdir()):
            os.chown(path, USER, USER)
        os.setgroups([])
        os.setgid(USER)
        os.setuid(USER)


def own_bluetooth(hub, token):
    """Lamps with this computer's Bluetooth. Loaded only with the option: without it, nothing touches D-Bus or MQTT."""
    from .bluetooth import Radio
    from .bluetooth.bluez import BlueZ
    from .bluetooth_lamps import BluetoothLamps, saved_lamps
    return BluetoothLamps(Radio(BlueZ()), token, source=lambda: saved_lamps(hub.networks), on_reply=hub.on_bluetooth_reply)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="lampui", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fixture", type=pathlib.Path, help="snapshot for a preview without Home Assistant")
    parser.add_argument("--settings", type=pathlib.Path, help="preview: start with these saved settings (never written)")
    parser.add_argument("--show-prefix", default="", help="preview: the option show_script_prefix")
    parser.add_argument("--port", type=int, default=8099, help="preview: port on 127.0.0.1")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    LOG.info("version %s", version())

    if args.fixture:
        store = Store()
        if args.settings:
            store.load(json.loads(args.settings.read_text(encoding="utf-8")))
        hub = FixtureHub(store, json.loads(args.fixture.read_text(encoding="utf-8")), args.show_prefix)
        app, host, port = make_app(hub, args.port), "127.0.0.1", args.port
        LOG.info("preview at http://127.0.0.1:%d/ (stop with Ctrl-C)", port)
    else:
        token = os.environ.pop("SUPERVISOR_TOKEN", "")
        if not token:
            sys.exit("Only Home Assistant's Supervisor can start this. For a preview use --fixture.")
        options = json.loads((DATA / "options.json").read_text(encoding="utf-8"))
        folder = DATA / "lampui"
        drop_rights(folder)
        hub = LiveHub(Store(folder / "saved.json"), "ws://supervisor/core/websocket", token, options.get("show_script_prefix") or "",
                      Networks(folder / "networks.json"), History(folder))
        hub.picture = Picture(folder / "property.jpg")
        if options.get("bluetooth") is True:
            hub.bluetooth = own_bluetooth(hub, token)
        app, host, port = make_app(hub), "0.0.0.0", 8099   # reachable inside the Supervisor's network; the guard admits its proxy only
    web.run_app(app, host=host, port=port, access_log=None, print=None, shutdown_timeout=SHUTDOWN_S)


if __name__ == "__main__":
    main()
