# src/streamforge/hosters/_byse_impl.py
"""Byse/Filemoon resolver."""
import json, re, time, base64
from binascii import hexlify
from hashlib import sha256
from os import urandom
from random import uniform
from urllib.parse import urljoin

import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from ecdsa import SigningKey, NIST256p
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ..pow import er


class ResolverError(Exception):
    pass


# ─── constants ──────────────────────────────────────────────────────────────

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:162.0) Gecko/20100101 Firefox/162.0"

PATTERN = (
    r'(?://|\.)((?:filemoon|cinegrab|moonmov|kerapoxy|furher|1azayf9w|81u6xl9d|f16px|sb1254w9megshle|'
    r'smdfs40r|bf0skv|z1ekv717|l1afav|222i8x|8mhlloqo|96ar|xcoic|f51rm|c1z39|boosteradx|vepoin|'
    r'streamlyplayero?|bxpway|'
    r'(?:embedplay)?byse(?:sayeveum|tayico|zejataos|koze|sukior|jikuar|fujedu|dikamoum|buho|wihe|lapuix)?)'
    r'\.(?:sx|top?|s?k?in|link|nl|wf|com|eu|art|pro|cc|xyz|org|fun|net|lol|online))'
    r'/(?:(?:e|d|download)/)?([0-9a-zA-Z]+)'
)

# All filemoon-family domains now serve the API from bxpway.org.
_FILEMOON_FAMILY = {
    'filemoon.to', 'filemoon.sx', 'filemoon.in', 'filemoon.link',
    'filemoon.wf', 'filemoon.eu', 'filemoon.art', 'filemoon.nl',
    'cinegrab.com', 'moonmov.pro',
}
_BYSE_REDIRECT = {'boosteradx.online', 'byse.sx', 'streamlyplayer.online'}

API_HEADERS = {
    'User-Agent': UA,
    'Accept': '*/*',
    'Accept-Encoding': 'gzip, deflate, br, zstd',
    'Accept-Language': 'de,en-US;q=0.9,en;q=0.8',
    'Connection': 'keep-alive',
    'Sec-Fetch-Dest': 'empty',
    'Sec-Fetch-Mode': 'cors',
    'Sec-Fetch-Site': 'cross-site',
}


# ─── base64 helpers ─────────────────────────────────────────────────────────

def _b64d(data, binary=False):
    if isinstance(data, str):
        data = data.encode()
    data += b'=' * (-len(data) % 4)
    out = base64.urlsafe_b64decode(data)
    return out if binary else out.decode()


def _b64e(data, strip=True):
    if isinstance(data, str):
        data = data.encode()
    out = base64.urlsafe_b64encode(data).decode()
    return out.rstrip('=') if strip else out


def _append_headers(headers):
    """Convert dict to yt-dlp's `|k=v&k=v` URL suffix."""
    return '|' + '&'.join(f'{k}={requests.utils.quote(str(v))}'
                          for k, v in headers.items())


# ─── challenge payloads ─────────────────────────────────────────────────────

def _fingerprint(n=16, lo=0.83, hi=0.94):
    """Fake browser fingerprint for the non-captcha playback path."""
    ctime = int(time.time())
    data = {
        'viewer_id': hexlify(urandom(n)).decode(),
        'device_id': hexlify(urandom(n)).decode(),
        'confidence': round(uniform(lo, hi), 2),
        'iat': ctime,
        'exp': ctime + 600,
    }
    blob = _b64e(json.dumps(data))
    sig  = _b64e(sha256(blob.encode()).digest())
    data['token'] = f'{blob}.{sig}'
    data.pop('iat'); data.pop('exp')
    return {'fingerprint': data}


def _attest(challenge):
    """ECDSA-signed challenge response for the captcha path."""
    sk = SigningKey.generate(curve=NIST256p, hashfunc=sha256)
    vk = sk.verifying_key.to_string()
    sig = sk.sign(challenge['nonce'].encode(), hashfunc=sha256)
    return {
        'viewer_id': '', 'device_id': '',
        'challenge_id': challenge['challenge_id'],
        'nonce': challenge['nonce'],
        'signature': _b64e(sig),
        'public_key': {
            'crv': 'P-256', 'ext': True, 'key_ops': ['verify'], 'kty': 'EC',
            'x': _b64e(vk[:32]), 'y': _b64e(vk[32:]),
        },
        'client': {
            'user_agent': UA,
            'platform': 'Android',
            'platform_version': '10.0.0',
            'model': 'TX6s',
        },
        'storage': {},
        'attributes': {'entropy': 'high'},
    }


# ─── encrypted playback payload ─────────────────────────────────────────────

def _reconstruct_key(parts, version):
    if version:
        v = int(version)
        parts = [parts[v - 1], parts[len(parts) - v]]
    return b''.join(_b64d(p, binary=True) for p in parts)


def _decrypt_playback(playback):
    key  = _reconstruct_key(playback['key_parts'], playback.get('version'))
    iv   = _b64d(playback['iv'], binary=True)
    blob = _b64d(playback['payload'], binary=True)  # ciphertext || 16-byte tag
    pt   = AESGCM(key).decrypt(iv, blob, None)
    return json.loads(pt.decode('latin-1'))


# ─── source selection ───────────────────────────────────────────────────────

def _best_source(sources):
    """Return the highest-resolution URL from [{label,url}, ...]."""
    if not sources:
        return None
    def q(s):
        nums = re.findall(r'(\d+)', s.get('label') or '')
        return int(nums[0]) if nums else 0
    return max(sources, key=q)['url']


# ─── main entry ─────────────────────────────────────────────────────────────

def extract(byse_link):
    m = re.search(PATTERN, byse_link)
    if not m:
        raise ResolverError('Invalid URL format')
    host, media_id = m.group(1), m.group(2)

    if host in _FILEMOON_FAMILY:
        host = 'bxpway.org'
    elif host in _BYSE_REDIRECT:
        host = 'streamlyplayero.online'

    web_url = f'https://{host}/e/{media_id}'
    ref = urljoin(web_url, '/')

    headers = dict(API_HEADERS, Referer=ref, Origin=ref[:-1])

    retry = Retry(total=2, read=2, connect=2, backoff_factor=0.5,
                  status_forcelist=(500, 502, 503, 504))
    session = requests.Session()
    session.mount('http://', HTTPAdapter(max_retries=retry))
    session.mount('https://', HTTPAdapter(max_retries=retry))
    session.headers.update(headers)

    def api(method, path, **kw):
        r = session.request(method, f'{ref}api/{path}', timeout=(15, 120), **kw)
        if r.status_code != 200:
            raise ResolverError(f'HTTP {r.status_code} on {method} {path}')
        return r.json()

    # 1. details — falls back to /embed/details when first one 404s
    embed = ''
    try:
        api('GET', f'videos/{media_id}/details')
    except ResolverError:
        embed = 'embed/'
        try:
            api('GET', f'videos/{media_id}/{embed}details')
        except ResolverError:
            raise ResolverError('Video Link Not Found')

    # 2. settings tells us whether a captcha is required
    settings = api('GET', f'videos/{media_id}/{embed}settings')

    # 3. playback — with or without captcha
    if settings.get('captcha_required'):
        challenge = api('POST', 'videos/access/challenge', data={})
        time.sleep(1)  # server-side rate gate
        attest = api('POST', 'videos/access/attest', json=_attest(challenge))
        fp = {k: attest[k] for k in ('token', 'viewer_id', 'device_id', 'confidence')}
        captcha = api('POST', f'videos/{media_id}/{embed}captcha',
                      json={'fingerprint': fp})
        solution = er(captcha['pow_nonce'], captcha['pow_difficulty'])
        if solution is None:
            raise ResolverError('Unable to solve captcha (timeout)')
        verify = api('POST', f'videos/{media_id}/{embed}captcha/verify',
                     json={'pow_token': captcha['pow_token'],
                           'solution': solution, 'fingerprint': fp})
        session.headers['X-Captcha-Token'] = verify.get('token')
        data = api('POST', f'videos/{media_id}/{embed}playback',
                   json={'fingerprint': fp})
    else:
        data = api('POST', f'videos/{media_id}/{embed}playback',
                   json=_fingerprint())

    # 4. pick the best source, follow CDN redirect to get asn-filled URL
    uri = _best_source(data.get('sources') or [])
    if uri:
        if uri.startswith('/'):
            uri = urljoin(ref, uri)
        final_url = requests.get(uri, headers=session.headers, timeout=30).url
        return final_url + _append_headers(session.headers)

    # 5. encrypted playback payload
    if data.get('playback'):
        decrypted = _decrypt_playback(data['playback'])
        uri = _best_source(decrypted.get('sources') or [])
        if uri:
            session.headers.pop('X-Captcha-Token', None)
            return uri + _append_headers(session.headers)

    raise ResolverError('No sources found')
