import argparse
import logging
import threading

from . import auth, monitor
from .operations import app_restart, app_status, registry
from .server import Server


def main(argv=None):
    parser = argparse.ArgumentParser(prog="emonos-supervisor")
    parser.add_argument("--socket", default="/run/emonos/supervisor.sock")
    parser.add_argument("--token-file", default="/mnt/data/emonos/supervisor.token")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(name)s %(message)s")
    token = auth.load_or_create_token(args.token_file)
    server = Server(args.socket, registry, token)
    logging.getLogger("emonos.supervisor").info("listening on %s", args.socket)
    stop = threading.Event()
    monitor.current = monitor.Monitor(app_status, app_restart)
    threading.Thread(target=monitor.current.run, args=(stop,), daemon=True).start()
    try:
        server.serve_forever()
    finally:
        stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
