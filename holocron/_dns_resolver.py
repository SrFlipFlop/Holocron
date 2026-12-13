"""Disposable stdlib resolver process: no application state or connections."""

import json
import socket
import sys


if __name__ == '__main__':
    try:
        addresses = socket.getaddrinfo(sys.argv[1], int(sys.argv[2]), type=socket.SOCK_STREAM)
        # Cap IPC output independently of publisher input and deduplicate in the parent.
        if len(addresses) > 256:
            raise OSError('Too many DNS results')
        print(json.dumps(addresses))
    except OSError:
        sys.exit(1)
