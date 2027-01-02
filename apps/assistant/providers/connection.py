"""The connection to the AI provider. It stays open between questions, because opening one is what fails on a bad network.

Measured here: one new connection in three stalled for more than 5 seconds, and none of 60 questions over an open one did.
"""
import logging
import socket
from http.cookiejar import DefaultCookiePolicy

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPSConnection
from urllib3.connectionpool import HTTPSConnectionPool
from urllib3.exceptions import ConnectTimeoutError, NewConnectionError, SSLError

logger = logging.getLogger(__name__)
# Seconds for each try. A connection that works is there in less than one, so it is better to try again than to wait.
TRIES = (1.5, 1.5, 2, 3, 4)
# Asks now and then whether the other side is still there, so a connection that died is noticed before a question is sent.
KEEP_ALIVE = [(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)] + [
    (socket.IPPROTO_TCP, getattr(socket, name), value) for name, value in (('TCP_KEEPIDLE', 30), ('TCP_KEEPINTVL', 10), ('TCP_KEEPCNT', 3))
    if hasattr(socket, name)]


class PatientConnection(HTTPSConnection):
    """Connects again when that stalls. Nothing has been sent by then, so no question is ever asked twice."""
    def connect(self):
        asked = self.timeout
        for number, wait in enumerate(TRIES, 1):
            self.timeout = wait
            try:
                super().connect()
                self.timeout = asked
                if self.sock is not None:
                    self.sock.settimeout(asked if isinstance(asked, (int, float)) else None)
                return
            except (OSError, ConnectTimeoutError, NewConnectionError, SSLError) as error:
                self.close()
                logger.warning('Connecting to the AI provider failed, try %s of %s: %s', number, len(TRIES), type(error).__name__)
        self.timeout = asked
        raise ConnectTimeoutError(self, 'No connection')


class PatientPool(HTTPSConnectionPool):
    ConnectionCls = PatientConnection


class PatientAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **options):
        super().init_poolmanager(*args, **options, socket_options=KEEP_ALIVE)
        self.poolmanager.pool_classes_by_scheme = {**self.poolmanager.pool_classes_by_scheme, 'https': PatientPool}


def opened():
    session = requests.Session()
    session.mount('https://', PatientAdapter(pool_maxsize=4))
    session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))  # One session for everybody, so it keeps nothing.
    return session


SESSION = opened()
