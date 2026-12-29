"""The web server's access log without what follows the "?" of an address (D254).

Google sends the browser back with a one-time code in the address, and the admin page searches by
email address. Neither belongs in a log (SECURITY.md section 12).
"""

import logging


class WithoutQuery(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn's arguments: client address, method, path with query, HTTP version, status.
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, path, version, code = record.args
            record.args = (client, method, str(path).partition("?")[0], version, code)
        return True


def hide_queries() -> None:
    log = logging.getLogger("uvicorn.access")
    if not any(isinstance(one, WithoutQuery) for one in log.filters):
        log.addFilter(WithoutQuery())
