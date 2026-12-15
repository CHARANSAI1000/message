"""The single way server code opens outside URLs with urllib: HTTPS only.

urllib also understands file:// and other schemes; a URL that ever came from configuration or data
(e.g. the token_uri inside the Firebase service-account file) must never be able to read local files
or talk plain HTTP. Every urllib call goes through `https_open`.
"""

import urllib.request


class InsecureURL(ValueError):
    pass


def https_open(request: urllib.request.Request | str, *, timeout: float):
    url = request.full_url if isinstance(request, urllib.request.Request) else request
    if not url.lower().startswith("https://"):
        raise InsecureURL("Only https:// URLs may be opened")
    # Scheme checked above, so the urlopen warning (Bandit B310) doesn't apply here.
    return urllib.request.urlopen(request, timeout=timeout)  # nosec B310
