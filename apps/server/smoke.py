from http.client import HTTPConnection
from time import sleep


def check(path):
    connection = HTTPConnection("127.0.0.1", 8000, timeout=3)
    try:
        connection.request("GET", path)
        return connection.getresponse().status
    finally:
        connection.close()


if __name__ == "__main__":
    for _ in range(30):
        try:
            if check("/health/ready/") == 200:
                break
        except OSError:
            pass
        sleep(1)
    else:
        raise SystemExit("Worker or HTTP service unavailable")
    for route, expected in (("/", 200), ("/static/dist/app.js", 200), ("/api/v1/sessions", 401)):
        if check(route) != expected:
            raise SystemExit("Unexpected HTTP status")
    print("Smoke checks passed.")
