"""SV Collection II: total units sold per barcode per store (new POSMena), written to sv2.json.
Runs in GitHub Actions every ~15 min. Credentials only from secrets POSMENA2_USER / POSMENA2_PASS (never printed).
Quantities only - no money - because the page is public."""
import os, sys, json, time, datetime
import requests

API2 = 'https://food-api.posmena.com'
FROM = datetime.date(2026, 12, 1)          # SV Collection II arrived 8/12; start of the new POSMena
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, '..', 'sv2.json')
CODES = set(json.load(open(os.path.join(HERE, 'sv2_codes.json'))))
SKU = json.load(open(os.path.join(HERE, 'sv2_sku.json')))  # Salla SKU text -> barcode
SKIP = ('ملغي', 'مسترجع', 'مرتجع', 'مرفوض', 'canceled', 'cancelled', 'refunded', 'restored')

S = requests.Session()
S.headers.update({'Abp.TenantId': os.environ.get('POSMENA2_TENANT_ID', '4109'),
                  'Content-Type': 'application/json', 'Accept': 'application/json'})


def utc(d, end=False):
    t = datetime.datetime(d.year, d.month, d.day, 23, 59, 59) if end else datetime.datetime(d.year, d.month, d.day)
    return (t - datetime.timedelta(hours=3)).strftime('%Y-%m-%dT%H:%M:%S.000Z')


def call(path, body, params, tries=5):
    err = ''
    for t in range(tries):
        if t:
            time.sleep(min(8, 2 ** t))
        try:
            r = S.post(API2 + '/api/services/app/' + path, params=params, json=body, timeout=240)
            if r.status_code == 200:
                return r.json()['result']
            err = str(r.status_code)
        except Exception as e:
            err = type(e).__name__
    sys.exit(f'{path} failed: {err}')


def rows_of(o):
    if isinstance(o, dict):
        if isinstance(o.get('itemsByMenuItem'), list):
            return o['itemsByMenuItem']
        for v in o.values():
            x = rows_of(v)
            if x:
                return x
    if isinstance(o, list):
        if o and isinstance(o[0], dict) and 'productCode' in o[0]:
            return o
        for v in o:
            x = rows_of(v)
            if x:
                return x
    return []


def product_report(d1, d2):
    r = call('Reports/ProductReportFB', {'isEndOfDay': True, 'from': utc(d1), 'to': utc(d2, True)},
             {'pageNumber': 0, 'pageSize': 50000})
    out = {}
    for x in rows_of(r):
        code = str(x.get('productCode') or '').strip()
        if code not in CODES:
            continue
        st = (x.get('storeName') or '').strip() or '?'
        out.setdefault(code, {}).setdefault(st, 0)
        out[code][st] += x.get('totalCount') or 0
    return out


def dec(v):
    """Power Automate sends the JSON base64-encoded (ASCII-safe); plain JSON also accepted."""
    v = (v or '').strip()
    if not v or v[:1] in '[{':
        return v
    import base64
    return base64.b64decode(v).decode('utf-8')


def salla():
    """Salla lines + order statuses sent by Power Automate (SVSalla_OrdersPull) as workflow inputs."""
    try:
        lines = json.loads(dec(os.environ.get('SALLA_LINES')) or '[]')
        orders = json.loads(dec(os.environ.get('SALLA_ORDERS')) or '[]')
    except Exception as e:
        print('salla input unreadable', type(e).__name__); return None
    if not lines and not orders:
        return None
    st = {str(o.get('Title')): str(o.get('Status') or '') for o in orders}
    out, skipped = {}, 0
    for l in lines:
        code = SKU.get(str(l.get('ItemCode') or '').strip())
        if not code or code not in CODES:
            continue
        s = st.get(str(l.get('Title')), '')
        if any(k in s.lower() for k in SKIP):
            skipped += 1; continue
        out[code] = out.get(code, 0) + (l.get('Qty') or 0)
    print('salla lines', len(lines), 'orders', len(orders), 'counted units', sum(out.values()), 'skipped (cancelled/returned)', skipped)
    return out


def main():
    if not os.environ.get('POSMENA2_USER') or not os.environ.get('POSMENA2_PASS'):
        sys.exit('missing secrets POSMENA2_USER / POSMENA2_PASS')
    body = {'userNameOrEmailAddress': os.environ['POSMENA2_USER'], 'password': os.environ['POSMENA2_PASS'],
            'rememberClient': False, 'tenancyName': os.environ.get('POSMENA2_TENANCY') or 'SAUDIA_GROUP'}
    r = S.post(API2 + '/api/TokenAuth/Authenticate', json=body, timeout=60)
    if r.status_code != 200 or not r.json().get('success'):
        sys.exit(f'LOGIN FAILED status={r.status_code}')
    S.headers['Authorization'] = 'Bearer ' + r.json()['result']['accessToken']
    now = datetime.datetime.utcnow() + datetime.timedelta(hours=3)
    today = now.date()
    sold = product_report(FROM, today)
    tday = product_report(today, today)
    sal = salla()
    if sal is None and os.path.exists(OUT):  # scheduled run without Salla data: keep the last Salla numbers
        try:
            prev = json.load(open(OUT)).get('sold', {})
            sal = {c: v['Salla'] for c, v in prev.items() if v.get('Salla')}
        except Exception:
            sal = {}
    for c, q in (sal or {}).items():
        sold.setdefault(c, {})['Salla'] = q
    stores = sorted({s for v in sold.values() for s in v}, key=lambda x: (x == 'Salla', x))
    data = {'updated': now.strftime('%Y-%m-%d %H:%M'), 'from': FROM.isoformat(), 'stores': stores,
            'sold': sold, 'today': {c: sum(v.values()) for c, v in tday.items()}}
    json.dump(data, open(OUT, 'w'), ensure_ascii=False, separators=(',', ':'))
    print('codes sold', len(sold), 'units', sum(sum(v.values()) for v in sold.values()),
          'today', sum(data['today'].values()), 'stores', stores)


main()
