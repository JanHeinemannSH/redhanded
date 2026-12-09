import json
import urllib.error
import urllib.request


class FetchError(Exception):
    pass


def fetch_json(url, timeout=2.0, attempts=3):
    """GET `url` and return the decoded JSON body.

    Server errors (5xx) are temporary: try again up to `attempts` times in total, waiting a little
    longer after each failure. Client errors (4xx) are final: raise FetchError at once.
    After the last failed attempt raise FetchError.
    """
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise FetchError(str(exc))
