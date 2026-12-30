"""Uses the site like several people at once, until a file appears. Fails when one request fails: visitors.py <domain> <stop file>"""
import http.client
import os
import socket
import ssl
import sys
import threading
import time

PAGES = ('/api/v1/health/', '/login', '/pravi-logo.png')
domain, stop = sys.argv[1:]
trust = ssl.create_default_context()
trust.check_hostname = False
trust.verify_mode = ssl.CERT_NONE
problems, seen, lock = [], [0], threading.Lock()


class Connection(http.client.HTTPSConnection):
    def connect(self):
        self.sock = trust.wrap_socket(socket.create_connection(('127.0.0.1', 443), 30), server_hostname=domain)


def visit(number):
    connection = None
    while not os.path.exists(stop):
        page = PAGES[seen[0] % len(PAGES)]
        try:
            # Half of them keep their connection open, as browsers do.
            if connection is None or number % 2:
                connection = Connection(domain, timeout=30)
            connection.request('GET', page, headers={'Host': domain})
            response = connection.getresponse()
            response.read()
            problem = None if response.status == 200 else f'{page} answered {response.status}'
        except (OSError, http.client.HTTPException) as error:
            problem, connection = f'{page}: {error!r}', None
        with lock:
            seen[0] += 1
            if problem:
                problems.append(f'{time.strftime("%H:%M:%S")} {problem}')
        time.sleep(0.05)


people = [threading.Thread(target=visit, args=(number,)) for number in range(6)]
for person in people:
    person.start()
for person in people:
    person.join()
print(f'{seen[0]} requests, {len(problems)} failed')
print('\n'.join(problems[:20]))
sys.exit(1 if problems or seen[0] < 50 else 0)
