import socket
import sys

from app import create_app

HOST, PORT = "127.0.0.1", 5000


def port_in_use(host, port):
    """Windows lets a second server bind a port that is already listening.

    Requests then reach whichever process Windows picks, often an old backend
    with old settings (for example one that still runs the LinkedIn scraper),
    so refuse to start instead.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        return probe.connect_ex((host, port)) == 0


app = create_app()

if __name__ == "__main__":
    if port_in_use(HOST, PORT):
        sys.exit(
            f"Another server is already listening on {HOST}:{PORT}, probably an older "
            "backend. Stop it (Ctrl+C in its window) and start this one again."
        )
    app.run(host=HOST, port=PORT, debug=False)
