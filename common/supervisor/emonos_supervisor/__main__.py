import argparse
import logging

from . import auth
from .operations import registry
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
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
