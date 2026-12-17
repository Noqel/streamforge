"""
VOE extractor - ported from the ResolveURL VoeResolver plugin.
Self-contained: no resolveurl.* dependency.
"""
import re
import json
import base64
import codecs
from urllib.parse import urljoin
import requests


class ResolverError(Exception):
    pass


# ---------------------------------------------------------------- utilities

def pick_source(sources):
    for label, url in sources:
        if (label or "").lower() in ("m3u8", "hls", "master"):
            return url
    for label, url in sources:
        if ".m3u8" in (url or "").lower():
            return url
    for label, url in sources:
        if url and "test-videos.co.uk" not in url:
            return url
    return None


def append_headers(headers):
    if not headers:
        return ''
    return '|' + '&'.join(
        [f'{k}={requests.utils.quote(str(v))}' for k, v in headers.items()]
    )


def scrape_sources(html, patterns=None, generic_patterns=False):
    if patterns is None:
        patterns = []
    sources = []
    for pattern in patterns:
        for match in re.finditer(pattern, html, re.DOTALL | re.IGNORECASE):
            url = match.group('url')
            label = match.group('label') if 'label' in match.groupdict() else 'unknown'
            sources.append((label, url))
    if generic_patterns:
        for pattern in [
            r'(?P<url>https?://[^\s"\']+\.m3u8[^\s"\']*)',
            r'(?P<url>https?://[^\s"\']+\.mp4[^\s"\']*)',
        ]:
            for match in re.finditer(pattern, html, re.IGNORECASE):
                sources.append(('generic', match.group('url')))
    return sources


def b64decode(data):
    if isinstance(data, str):
        data = data.encode('utf-8')
    missing = len(data) % 4
    if missing:
        data += b'=' * (4 - missing)
    return base64.b64decode(data).decode('utf-8', errors='ignore')


# ---------------------------------------------------------------- resolver

class VoeResolver:
    name = 'Voe'
    domains = [
        'voe.sx', 'voe-unblock.com', 'voe-unblock.net', 'voeunblock.com', 'un-block-voe.net',
        'voeunbl0ck.com', 'voeunblck.com', 'voeunblk.com', 'voe-un-block.com', 'jonathansociallike.com',
        'voeun-block.net', 'v-o-e-unblock.com', 'edwardarriveoften.com', 'nathanfromsubject.com',
        'audaciousdefaulthouse.com', 'launchreliantcleaverriver.com', 'kennethofficialitem.com',
        'reputationsheriffkennethsand.com', 'fittingcentermondaysunday.com', 'lukecomparetwo.com',
        'housecardsummerbutton.com', 'fraudclatterflyingcar.com', 'wolfdyslectic.com',
        'bigclatterhomesguideservice.com', 'uptodatefinishconferenceroom.com', 'jayservicestuff.com',
        'realfinanceblogcenter.com', 'tinycat-voe-fashion.com', '35volitantplimsoles5.com',
        '20demidistance9elongations.com', 'telyn610zoanthropy.com', 'toxitabellaeatrebates306.com',
        'greaseball6eventual20.com', '745mingiestblissfully.com', '19turanosephantasia.com',
        '30sensualizeexpression.com', '321naturelikefurfuroid.com', '449unceremoniousnasoseptal.com',
        'guidon40hyporadius9.com', 'cyamidpulverulence530.com', 'boonlessbestselling244.com',
        'antecoxalbobbing1010.com', 'matriculant401merited.com', 'scatch176duplicities.com',
        'availedsmallest.com', 'counterclockwisejacky.com', 'simpulumlamerop.com', 'paulkitchendark.com',
        'metagnathtuggers.com', 'gamoneinterrupted.com', 'chromotypic.com', 'crownmakermacaronicism.com',
        'generatesnitrosate.com', 'yodelswartlike.com', 'figeterpiazine.com', 'strawberriesporail.com',
        'valeronevijao.com', 'timberwoodanotia.com', 'apinchcaseation.com', 'nectareousoverelate.com',
        'nonesnanking.com', 'kathleenmemberhistory.com', 'stevenimaginelittle.com', 'jamiesamewalk.com',
        'bradleyviewdoctor.com', 'sandrataxeight.com', 'graceaddresscommunity.com', 'shannonpersonalcost.com',
        'cindyeyefinal.com', 'michaelapplysome.com', 'sethniceletter.com', 'brucevotewithin.com',
        'rebeccaneverbase.com', 'loriwithinfamily.com', 'roberteachfinal.com', 'erikcoldperson.com',
        'jasminetesttry.com', 'heatherdiscussionwhen.com', 'robertplacespace.com', 'alleneconomicmatter.com',
        'josephseveralconcern.com', 'donaldlineelse.com', 'lisatrialidea.com', 'toddpartneranimal.com',
        'jamessoundcost.com', 'brittneystandardwestern.com', 'sandratableother.com', 'robertordercharacter.com',
        'maxfinishseveral.com', 'chuckle-tube.com', 'kristiesoundsimply.com', 'adrianmissionminute.com',
        'richardsignfish.com', 'jennifercertaindevelopment.com', 'diananatureforeign.com', 'goofy-banana.com',
        'mariatheserepublican.com', 'johnalwayssame.com', 'kellywhatcould.com', 'jilliandescribecompany.com',
        'lukesitturn.com', 'mikaylaarealike.com', 'christopheruntilpoint.com', 'walterprettytheir.com',
        'crystaltreatmenteast.com', 'lauradaydo.com', 'smoki.cc', 'lancewhosedifficult.com',
        'ogladaj.me', 'dianaavoidthey.com', 'jefferycontrolmodel.com', 'marissasharecareer.com',
        'charlestoughrace.com', 'ianrequireadult.com', 'timmaybealready.com', 'jessicayeahcatch.com',
        'kinoger.ru', 'johnbeyondnation.com', 'jeanprofessorcentral.com', 'juliewomanwish.com',
        'garylargeavailable.com', 'jennifereconomicgive.com', 'pamelachangemission.com',
        'ellenpoliticalfollow.com', 'caseyimpactstation.com', 'matthewhotelscience.com',
        'jessicachoosemake.com', 'stevenfamilyedge.com', 'tracylocalschool.com', 'eugenemakedraw.com', 'johnfullwonder.com',
        'katherineschoolphone.com', 'jamesbornmain.com', 'jeremyparticipantanything.com', 'teresapoliticallearn.com',
        'megankiddifference.com', 'claireguessthousand.com', 'derricknationtop.com',
        'jamespatterncamera.com', 'ashleyhardat.com', 'shanelocaldog.com', 'shannoncoldalready.com',
        'susanexpectcare.com', 'arianathankspecial.com', 'caseyseemavoid.com', 'loritrainingstate.com',
        'juliaeachsomeone.com', 'allisonargueworker.com',
    ]
    domains += ['voeunblock{}.com'.format(x) for x in range(1, 11)]
    pattern = (
        r'(?://|\.)((?:audaciousdefaulthouse|launchreliantcleaverriver|kennethofficialitem|'
        r'reputationsheriffkennethsand|fittingcentermondaysunday|paulkitchendark|'
        r'housecardsummerbutton|fraudclatterflyingcar|35volitantplimsoles5.com|sethniceletter|'
        r'bigclatterhomesguideservice|uptodatefinishconferenceroom|edwardarriveoften|'
        r'realfinanceblogcenter|tinycat-voe-fashion|20demidistance9elongations|michaelapplysome|'
        r'telyn610zoanthropy|toxitabellaeatrebates306|greaseball6eventual20|jayservicestuff|'
        r'745mingiestblissfully|19turanosephantasia|30sensualizeexpression|sandrataxeight|'
        r'321naturelikefurfuroid|449unceremoniousnasoseptal|guidon40hyporadius9|brucevotewithin|'
        r'cyamidpulverulence530|boonlessbestselling244|antecoxalbobbing1010|lukecomparetwo|'
        r'matriculant401merited|scatch176duplicities|availedsmallest|stevenimaginelittle|'
        r'counterclockwisejacky|simpulumlamerop|wolfdyslectic|nectareousoverelate|kellywhatcould|'
        r'metagnathtuggers|gamoneinterrupted|chromotypic|crownmakermacaronicism|diananatureforeign|'
        r'yodelswartlike|figeterpiazine|strawberriesporail|valeronevijao|timberwoodanotia|'
        r'generatesnitrosate|apinchcaseation|nonesnanking|kathleenmemberhistory|goofy-banana|'
        r'jamiesamewalk|bradleyviewdoctor|graceaddresscommunity|shannonpersonalcost|cindyeyefinal|'
        r'rebeccaneverbase|loriwithinfamily|roberteachfinal|erikcoldperson|jasminetesttry|'
        r'heatherdiscussionwhen|robertplacespace|alleneconomicmatter|josephseveralconcern|'
        r'donaldlineelse|lisatrialidea|toddpartneranimal|jamessoundcost|brittneystandardwestern|'
        r'sandratableother|robertordercharacter|maxfinishseveral|chuckle-tube|kristiesoundsimply|'
        r'adrianmissionminute|nathanfromsubject|richardsignfish|jennifercertaindevelopment|'
        r'jonathansociallike|mariatheserepublican|johnalwayssame|jilliandescribecompany|'
        r'lukesitturn|mikaylaarealike|christopheruntilpoint|walterprettytheir|crystaltreatmenteast|'
        r'lauradaydo|smoki|lancewhosedifficult|ogladaj|dianaavoidthey|jefferycontrolmodel|marissasharecareer|'
        r'charlestoughrace|ianrequireadult|timmaybealready|jessicayeahcatch|kinoger|johnbeyondnation|'
        r'jeanprofessorcentral|juliewomanwish|garylargeavailable|jennifereconomicgive|'
        r'pamelachangemission|ellenpoliticalfollow|caseyimpactstation|matthewhotelscience|'
        r'jessicachoosemake|stevenfamilyedge|tracylocalschool|eugenemakedraw|johnfullwonder|'
        r'katherineschoolphone|jamesbornmain|jeremyparticipantanything|teresapoliticallearn|'
        r'megankiddifference|claireguessthousand|derricknationtop|jamespatterncamera|ashleyhardat|'
        r'shanelocaldog|shannoncoldalready|susanexpectcare|arianathankspecial|caseyseemavoid|'
        r'loritrainingstate|juliaeachsomeone|allisonargueworker|'
        r'(?:v-?o-?e)?(?:-?un-?bl[o0]?c?k\d{0,2})?(?:-?voe)?)\.(?:sx|com|net|cc|me|ru))/'
        r'(?:e/)?([0-9A-Za-z]+)'
    )

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': (
                'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                'AppleWebKit/537.36 (KHTML, like Gecko) '
                'Chrome/120.0.0.0 Safari/537.36'
            ),
            'Referer': 'https://aniworld.to/',
        })

    # ------------------------------------------------------------ public API

    def get_media_url(self, host, media_id):
        web_url = self.get_url(host, media_id)
        headers = {'User-Agent': self.session.headers['User-Agent']}

        html = self._get_page(web_url, headers)

        # Follow JS based redirects (mirror -> mirror -> mirror)
        while 'const currentUrl' in html:
            r = re.search(r"""window\.location\.href\s*=\s*'([^']+)""", html)
            if not r:
                break
            web_url = r.group(1)
            html = self._get_page(web_url, headers)

        # Optional altcha captcha - not present on every mirror
        if 'altcha-widget' in html:
            raise ResolverError(
                'VOE requires altcha captcha - not implemented in this port'
            )

        # --- 1. LUT based decode (ResolveURL primary path) -------------------
        r = re.search(
            r'json">\["([^"]+)"]</script>.*?<script\s*src="([^"]+)',
            html, re.DOTALL,
        )
        if r:
            try:
                html2 = self._get_page(urljoin(web_url, r.group(2)), headers)
                repl = re.search(r"(\[(?:'\W{2}'[,\]]){1,9})", html2)
                if repl:
                    data = self.voe_decode(r.group(1), repl.group(1))
                    stream = self._pick_from_decoded(data, headers)
                    if stream:
                        return stream
            except Exception:
                pass  # fall through to generic decode

        # --- 2. Generic strip decode (voe_dl style fallback) -----------------
        m = re.search(
            r'<script\s+type=["\']application/json["\']\s*>\s*(\[.+?\])\s*</script>',
            html, re.DOTALL,
        )
        if m:
            try:
                arr = json.loads(m.group(1))
                if isinstance(arr, list) and arr and isinstance(arr[0], str):
                    data = self.voe_decode_generic(arr[0])
                    if isinstance(data, dict):
                        stream = self._pick_from_decoded(data, headers)
                        if stream:
                            return stream
            except Exception:
                pass

        # --- 3. Last resort: raw HTML scrape --------------------------------
        sources = scrape_sources(
            html,
            patterns=[
                r'''mp4["']:\s*["'](?P<url>[^"']+)["'],\s*["']video_height["']:\s*(?P<label>[^,]+)''',
                r'''hls':\s*'(?P<url>[^']+)''',
                r'''hls":\s*"(?P<url>[^"]+)",\s*"video_height":\s*(?P<label>[^,]+)''',
            ],
            generic_patterns=False,
        )
        if sources:
            picked = pick_source(sources)
            if picked and 'test-videos.co.uk' not in picked:
                return picked + append_headers(headers)

        raise ResolverError('No video found')

    def get_url(self, host, media_id):
        return 'https://{host}/e/{media_id}'.format(host=host, media_id=media_id)

    # ------------------------------------------------------------ internal

    def _get_page(self, url, headers):
        """Fetch a page, following redirect chains up to 30 hops."""
        try:
            r = self.session.get(
                url, headers=headers, timeout=30, allow_redirects=True,
            )
            r.raise_for_status()
            return r.text
        except requests.RequestException as e:
            raise ResolverError('HTTP error: {0}'.format(e))

    @staticmethod
    def _pick_from_decoded(data, headers):
        """Given a decoded payload dict, return the best stream URL or None."""
        direct = (data.get('direct_access_url') or '').strip()
        source = (data.get('source') or '').strip()

        # Prefer direct MP4 only when the server allows it
        if data.get('direct_access_allowed') is not False and direct:
            return direct + append_headers(headers)

        # Otherwise the m3u8 'source'
        if source:
            return source + append_headers(headers)

        # Some mirrors expose MP4s under 'fallback'
        for fb in data.get('fallback') or []:
            if isinstance(fb, dict) and fb.get('file'):
                return fb['file'] + append_headers(headers)

        return None

    @staticmethod
    def voe_decode(ct, luts):
        """ResolveURL LUT-based decode (rot13 letters, strip LUT, b64, -3, reverse, b64, json)."""
        lut = [
            ''.join([('\\' + x) if x in '.*+?^${}()|[]\\' else x for x in i])
            for i in luts[2:-2].split("','")
        ]
        txt = ''
        for i in ct:
            x = ord(i)
            if 64 < x < 91:
                x = (x - 52) % 26 + 65
            elif 96 < x < 123:
                x = (x - 84) % 26 + 97
            txt += chr(x)
        for i in lut:
            txt = re.sub(i, '', txt)
        ct = b64decode(txt)
        txt = ''.join([chr(ord(i) - 3) for i in ct])
        txt = b64decode(txt[::-1])
        return json.loads(txt)

    @staticmethod
    def voe_decode_generic(payload):
        """Generic strip decode - matches voe_dl's pipeline."""
        try:
            s = codecs.encode(payload, 'rot_13')
            s = re.sub(r'[^A-Za-z0-9]', '', s)
            b = base64.b64decode(s + '=' * (-len(s) % 4))
            b = bytes((byte - 3) % 256 for byte in b)
            b = b[::-1]
            b = base64.b64decode(b + b'=' * (-len(b) % 4))
            return json.loads(b.decode('utf-8', errors='replace'))
        except Exception:
            return None


# ---------------------------------------------------------------- entrypoint

def extract_voe(voe_url):
    """Extract the direct HLS/mp4 URL from a VOE link."""
    match = re.search(VoeResolver.pattern, voe_url)
    if not match:
        raise ResolverError('Invalid VOE URL')
    host = match.group(1)
    media_id = match.group(2)
    resolver = VoeResolver()
    return resolver.get_media_url(host, media_id)
