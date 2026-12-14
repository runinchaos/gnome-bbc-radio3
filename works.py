"""Resolve a BBC track to an Apple Music Classical work, never an album."""
import json
import re
import subprocess
import sys
import unicodedata
from urllib.parse import quote

BASE = 'https://classical.music.apple.com'
CAT = re.compile(r'\b(Op|WoO|BWV|HWV|K|KV|RV|D|S|BuxWV|WAB|Hob|TWV|D[ée]est|Wq|Sib|Sz|B[.]?W[.]?V|FP|L|B|Z|H|M|CD|FS|JW|SWV|Kirkpatrick)\.?\s*((?:[IVX]+:)?\d+[a-z]?(?:[.:]\d+[a-z]?)?)(?:\s*(?:,?\s*No\.?|/)\s*(\d+[a-z]?))?\b', re.I)
KEY = re.compile(r'\b([a-g])\s*(flat|sharp)?\s+(major|minor)\b')
NUMBER = re.compile(r'\bno\s*(\d+[a-z]?)\b')
STATE = re.compile(r'<script\b[^>]*\bid=["\x27]?serialized-server-data\b[^>]*>(.*?)</script>', re.S)
SLUG = re.compile(r'[a-zA-Z0-9_-]{3,180}')
SKIP = set('a an the of for in with and to on de la le der das die from arr version movement mvt'.split())


def norm(s):
    s = unicodedata.normalize('NFKD', s.casefold())
    s = ''.join(x for x in s if not unicodedata.combining(x))
    return ' '.join(re.findall(r'[a-z0-9]+', s))


def catalogue(s):
    match = CAT.search(s)
    if not match:
        return None
    family, ident, part = match.groups()
    family = family.lower().replace('.', '')
    return ('k' if family in ('kv', 'kirkpatrick') else family, ident.lower(), (part or '').lower())


def fetch(q):
    url = BASE + '/cn/search?l=en&term=' + quote(q, safe='')
    try:
        data = subprocess.run(['/usr/bin/curl', '-q', '--noproxy', '*', '--compressed',
            '-fsSL', '--proto', '=https', '--max-redirs', '2', '--max-time', '3.8',
            '--max-filesize', '2500000', url], stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=5, check=True).stdout
        return data.decode('utf-8')
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return ''


def works(html):
    # Some Apple search pages expose a work only in the track heading.
    match = STATE.search(html)
    if not match:
        return
    sections = json.loads(match[1])['data'][0]['data']['sections']
    for section in sections:
        for item in section.get('items') or []:
            if item.get('type') == 'work':
                head = (item.get('action') or {}).get('header') or {}
                path = item.get('url') or ''
                if not path.startswith('/cn/work/'):
                    continue
                slug = path[9:]
                title = head.get('title') or item.get('title')
                subtitle = head.get('subtitle') or item.get('subtitle') or ''
                composer = head.get('composerName') or ''
                track = ''
            elif item.get('type') == 'track':
                head = item.get('header') or {}
                dest = (head.get('segue') or {}).get('destination') or {}
                if dest.get('pageType') != 'work':
                    continue
                slug = dest.get('id')
                composer, _, title = (head.get('title') or '').partition(': ')
                subtitle = ''
                track = item.get('title') or ''
            else:
                continue
            if title and slug and SLUG.fullmatch(slug):
                yield slug, composer, title, subtitle, track


def core(title):
    text = re.split(r'\s*\((?:\d+(?:st|nd|rd|th)?\s*(?:mvt|mov)|selection|excerpt|arr\.|from\s|version|ballet\b)|\s+[-–—]\s+|:\s+|,?\s+\b(?:Op|BWV|HWV|RV|KV|K|D)\.?\s*\d', title, maxsplit=1, flags=re.I)[0]
    return re.sub(r"\s+['‘“\"].+['’”\"]\s*$", '', text).strip(' .,;')


def queries(artist, title, primary, alt):
    yield primary
    # A title can be more specific than the opus shared by a whole set.
    source = re.search(r'\(([^()]{4,80})\)\s*$', title)
    if source and re.match(r'[A-Z]', source[1]) and not re.search(
            r'\b(mvt|movement|excerpt|version|arr|ballet|finale|from|overture|selection|allegro|adagio|chaconne|opus|op)\b',source[1],re.I):
        yield artist + ' ' + source[1]
    suite = re.match(r'(.+?),\s*(?:concert )?suite\b.*?\b(1[789]\d\d)\b', title, re.I)
    if suite:
        yield artist + ' ' + suite[1] + ' Suite ' + suite[2]
    stem = core(title)
    if '(' in stem:
        stem = stem.split('(')[0].strip()
    extra = ' '.join([artist, stem]).strip()
    if stem and extra != primary:
        yield extra
    if alt and alt not in (primary, extra):
        yield alt


def score(artist, title, primary, candidate):
    slug, composer, name, sub, track = candidate
    person = set(norm(composer + ' ' + slug).split())
    names = [norm(p).split() for p in re.split(r'\s+(?:&|and)\s+|,\s+', artist)]
    names = [n for n in names if n and len(n[-1]) > 1]
    if not any(n[-1] in person for n in names):
        return 0
    # Distinguish members of a composer family when full names are available.
    if len(names) == 1 and len(names[0]) > 1 and len(norm(composer).split()) > 1:
        source_first = names[0][0]
        dest_first = norm(composer).split()[0]
        if source_first[0] != dest_first[0] and source_first not in person and names[0][-1] in (
                'bach', 'strauss', 'mozart', 'schumann', 'haydn', 'scarlatti', 'mendelssohn'):

            return 0
    a = norm(title)
    b = norm(name + ' ' + sub)
    ka, kb = KEY.search(a), KEY.search(b)
    if ka and kb and ka.groups() != kb.groups():
        return 0
    want = catalogue(title)
    found = catalogue(sub.split('·')[0]) or catalogue(name)
    if want and found and want[0] == found[0]:
        if want[1] != found[1] or (want[2] and found[2] and want[2] != found[2]):
            return 0
        if not want[2] and found[2]:
            num = NUMBER.search(norm(core(title)))
            return 100 if num and num[1] == found[2] else 0
        if not want[2] or want[2] == found[2]:
            return 100
    x, y = NUMBER.search(norm(core(title))), NUMBER.search(b)
    if x and y and x[1] != y[1]:
        return 0
    if x and not y and not want:
        return 0
    src, dst = norm(core(title)), norm(name)
    if not src or not dst:
        return 0
    parent = re.search(r'\(([^()]{4,80})\)\s*$', title)
    if parent and norm(parent[1]) and (norm(parent[1]) == dst or
            norm(parent[1]) in [norm(n) for n in re.findall(r'“([^”]+)”', sub)]):
        if norm(parent[1]) not in ('overture','finale','allegro','adagio','intermezzo','chaconne'):
            return 96
    if dst == src or (norm(primary) == dst and len(dst) >= 8):
        return 93
    bare = re.sub(r'\s+in [a-g](?: flat| sharp)? (?:major|minor)$', '', dst)
    if len(bare) >= 7 and a.startswith(bare + ' '):
        return 92
    if track and len(norm(track)) >= 8 and norm(track) == a and ':' not in track:
        return 88
    if x and y and x[1] == y[1]:
        # Matching numbers alone should not mix symphonies, quartets or
        # concertos for different instruments.
        subjects = set('symphony sonata quartet trio quintet concerto suite violin piano cello horn flute oboe organ clarinet'.split())
        required = subjects.intersection(src.split())
        if required and required <= set(dst.split()):
            return 88
    # Accept a named parent work for a movement, but never a key alone.
    if len(dst) >= 5 and (' ' + dst + ' ') in (' ' + a + ' '):
        return 84
    left = set(src.split()) - SKIP
    right = set(b.split()) - SKIP
    if len(left) >= 2 and left <= right and (not want or not found or want[0] != found[0]):
        return 82
    return 0


def resolve(artist, title, primary, alt, load=fetch):
    fallback = None
    for q in list(dict.fromkeys(queries(artist, title, primary, alt)))[:2]:
        html = load(q)
        if not html:
            continue
        if not fallback and not re.search(r'No Results Found|No Results for|没有搜索结果', html, re.I):
            fallback = q
        ranked = {}
        try:
            candidates = list(works(html))
            # Track headings omit catalogue numbers. Do not let those headings
            # override a contradictory number on the work's own search card.
            cards = {c[0]: c for c in candidates if not c[4]}
            for cand in candidates:
                slug = cand[0]
                card = cards.get(slug)
                if card and cand[4]:
                    cand = card[:4] + (cand[4],)
                value = score(artist, title, primary, cand)
                if (not value and 'Suite ' in q and re.search(r'1[789]\d\d$',q) and card and norm(artist) and
                    norm(artist).split()[-1] in norm(card[1]).split() and
                    set(norm(q).split()) - set(norm(artist).split()) - SKIP - {q.split()[-1]} <= set(norm(card[2]).split())):
                    value = 81
                if value:
                    ranked[slug] = max(ranked.get(slug, 0), value)
        except (IndexError, ValueError, AttributeError, TypeError, KeyError):
            continue
        order = sorted(ranked, key=ranked.get, reverse=True)
        if order and (len(order) == 1 or ranked[order[0]] - ranked[order[1]] >= 6):
            return BASE + '/cn/work/' + order[0]
    return BASE + '/cn/search?term=' + quote(fallback or primary, safe='')


if __name__ == '__main__':
    print(resolve(*sys.argv[1:5]))
