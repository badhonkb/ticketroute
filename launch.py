"""Run TicketRoute and open the local address."""
from threading import Thread
import time
import webbrowser

import uvicorn


def open_when_ready(server, url):
    for _ in range(150):
        if server.started:
            webbrowser.open(url)
            return
        if server.should_exit:
            return
        time.sleep(0.2)


def main():
    host = "127.0.0.1"
    port = 8000
    url = f"http://{host}:{port}/"
    server = uvicorn.Server(uvicorn.Config("app:app", host=host, port=port))
    Thread(target=open_when_ready, args=(server, url), daemon=True).start()
    print(f"TicketRoute will open at {url}. Press Ctrl+C to stop.", flush=True)
    server.run()


if __name__ == "__main__":
    main()
