"""Run: backend/venv/bin/python backend/tests/test_client_ip.py.

Unit checks for app.utils.logging._client_ip using disposable Flask request
contexts; no database, schedulers, live services, or .env required.
"""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flask import Flask
# Importing app normally loads a local .env via app.config; tests must not read it.
with patch('dotenv.load_dotenv'):
    from app.utils.logging import _client_ip, IP_MAX_LEN


def check():
    app = Flask(__name__)

    def ip_for(remote_addr, xff=None):
        headers = {'X-Forwarded-For': xff} if xff is not None else {}
        with app.test_request_context(
            '/', environ_overrides={'REMOTE_ADDR': remote_addr}, headers=headers
        ):
            return _client_ip()

    # (a) Remote loopback + XFF -> IP user tercatat (jalur SSR frontend /
    # reverse proxy lokal yang memanggil backend via 127.0.0.1/::1).
    assert ip_for('127.0.0.1', '203.0.113.55') == '203.0.113.55'
    assert ip_for('::1', '203.0.113.55') == '203.0.113.55'
    print('PASS: loopback remote trusts XFF')

    # (b) Remote non-loopback + XFF palsu -> remote_addr (anti-spoofing:
    # klien langsung bisa mengarang XFF, jadi tidak boleh dipercaya).
    assert ip_for('198.51.100.9', '203.0.113.55') == '198.51.100.9'
    print('PASS: non-loopback remote ignores forged XFF')

    # (c) Tanpa XFF -> remote_addr apa adanya.
    assert ip_for('198.51.100.9') == '198.51.100.9'
    assert ip_for('127.0.0.1') == '127.0.0.1'
    print('PASS: no XFF falls back to remote_addr')

    # (d) XFF berantai "user, proxy" dari loopback -> entri pertama (klien).
    assert ip_for('127.0.0.1', '203.0.113.55, 10.0.0.1, 10.0.0.2') == '203.0.113.55'
    print('PASS: chained XFF keeps first (client) entry')

    # XFF entri pertama kosong -> tetap remote_addr.
    assert ip_for('127.0.0.1', ' , 10.0.0.1') == '127.0.0.1'
    print('PASS: empty first XFF entry ignored')

    # Batas panjang kolom system_logs.ip_address tetap berlaku.
    long_ip = '1' * (IP_MAX_LEN + 15)
    assert ip_for('127.0.0.1', long_ip) == long_ip[:IP_MAX_LEN]
    print('PASS: IP truncated to column limit')

    # Tanpa request context (mis. dipanggil dari scheduler) -> None.
    assert _client_ip() is None
    print('PASS: no request context returns None')

    print('ALL CHECKS PASSED')


if __name__ == '__main__':
    check()
