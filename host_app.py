import threading
import time
from urllib import error, request

import backend
import bot


def wait_for_backend(timeout_seconds=20):
    deadline = time.time() + timeout_seconds
    health_url = f"http://127.0.0.1:{backend.API_PORT}/api/health"
    last_error = None

    while time.time() < deadline:
        try:
            with request.urlopen(health_url, timeout=2) as response:
                if response.status == 200:
                    return
        except (error.URLError, TimeoutError) as exc:
            last_error = exc
            time.sleep(0.5)

    raise RuntimeError(f"Backend did not start in time: {last_error}")


def main():
    backend_thread = threading.Thread(target=backend.run, daemon=True)
    backend_thread.start()
    wait_for_backend()
    bot.run()


if __name__ == "__main__":
    main()
