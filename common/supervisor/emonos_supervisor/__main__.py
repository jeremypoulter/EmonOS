import argparse
import logging

from . import auth
from .operations import registry
from .server import Server


def main(argv=None):
    parser = argparse.ArgumentParser(prog="emonos-supervisor")
    parser.add_argument("--socket", default="/run/emonos/supervisor.sock")
    parser.add_argument("--token-file", default="/mnt/data/emonos/supervisor.token")
    parser.add_argument("--peer-uid", type=int, action="append", default=None,
                        help="uid allowed read-only calls without the token (default: 33, the web container's www-data)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(name)s %(message)s")
    token = auth.load_or_create_token(args.token_file)
    peer_uids = [33] if args.peer_uid is None else args.peer_uid
    server = Server(args.socket, registry, token, peer_uids=peer_uids,
                    socket_gid=peer_uids[0] if peer_uids else None)
    logging.getLogger("emonos.supervisor").info("listening on %s", args.socket)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
