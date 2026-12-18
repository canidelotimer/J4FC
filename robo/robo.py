#!/usr/bin/env python3
"""Robô do Estudo em Família (corre no GitHub Actions).

1. Lê, do mesmo canal que os telemóveis usam, o que ficou decidido para cada quinta-feira
   e escreve o calendario.ics (sexta: quiz · quarta 9:00: "amanhã há estudo" · quinta: estudo).
2. Uma vez por semana vai ao jw.org buscar matérias novas e junta-as ao materias.json.
   Só aceita páginas do jw.org; o título vem da própria página (og:title).
"""
import base64, datetime as dt, hashlib, html, json, os, re, sys, time, urllib.parse, urllib.request
from zoneinfo import ZoneInfo

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.environ.get('GITHUB_WORKSPACE') or os.getcwd()   # pasta principal do repositório
CODIGO = os.environ.get('FAMILIA_CODIGO', 'A8F9-ZE9Q').strip().upper()
BROKERS = [b for b in os.environ.get('BROKERS', 'broker.hivemq.com,broker.emqx.io').split(',') if b]
LX = ZoneInfo('Europe/Lisbon')
TEMAS = {'pregacao': 'Ativos na pregação', 'casal': 'Família unida e amor no casal', 'necessidades': 'As necessidades da nossa família'}
BROADCAST = ('JW Broadcasting — programa mensal', 'https://www.jw.org/pt-pt/biblioteca/videos/#pt-pt/categories/StudioMonthlyPrograms')

def sha(s): return hashlib.sha256(s.encode()).digest()
KEY = sha('familia-msg|' + CODIGO)
BASE = 'familia/' + sha('familia-topic|' + CODIGO).hex()[:24]

# ───────────────────────── 1) resultados via MQTT ─────────────────────────
def abrir(txt):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives import padding
    raw = base64.b64decode(txt)
    d = Cipher(algorithms.AES(KEY), modes.CBC(raw[:16])).decryptor()
    pt = d.update(raw[16:]) + d.finalize()
    u = padding.PKCS7(128).unpadder()
    return json.loads(u.update(pt) + u.finalize())

def melhor(a, b):
    if not a: return b
    if not b: return a
    return b if (b.get('t') or 0) > (a.get('t') or 0) else a

def ler_resultados(segundos=10):
    import paho.mqtt.client as mqtt
    res = {}
    def on_msg(c, u, m):
        p = m.topic[len(BASE) + 1:].split('/')
        if len(p) == 2 and p[0] == 'r':
            try: res[p[1]] = melhor(res.get(p[1]), abrir(m.payload.decode()))
            except Exception: pass
    clientes = []
    for host in BROKERS:
        try:
            host, _, porta = host.partition(':')
            c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='famrobo_' + os.urandom(4).hex())
            c.on_message = on_msg
            c.on_connect = lambda c, u, f, rc, p=None: c.subscribe(BASE + '/r/+', qos=1)
            c.connect(host, int(porta or 1883), 30); c.loop_start(); clientes.append(c)
        except Exception as e:
            print('broker falhou', host, e)
    time.sleep(segundos)
    for c in clientes: c.loop_stop(); c.disconnect()
    print('resultados lidos:', len(res))
    return res

# ───────────────────────── calendário ─────────────────────────
VTZ = ('BEGIN:VTIMEZONE\r\nTZID:Europe/Lisbon\r\nBEGIN:DAYLIGHT\r\nTZOFFSETFROM:+0000\r\nTZOFFSETTO:+0100\r\nTZNAME:WEST\r\n'
       'DTSTART:19700329T010000\r\nRRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU\r\nEND:DAYLIGHT\r\nBEGIN:STANDARD\r\nTZOFFSETFROM:+0100\r\n'
       'TZOFFSETTO:+0000\r\nTZNAME:WET\r\nDTSTART:19701025T020000\r\nRRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU\r\nEND:STANDARD\r\nEND:VTIMEZONE\r\n')

def txt(s): return str(s).replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,').replace('\n', '\\n')
def dobrar(linha):
    b = linha.encode(); out = []
    while len(b) > 74:
        i = 74
        while (b[i] & 0xC0) == 0x80: i -= 1
        out.append(b[:i].decode()); b = b' ' + b[i:]
    out.append(b.decode()); return '\r\n'.join(out)

def evento(uid, inicio, minutos, titulo, desc, alarme_min, url=None, seq=0, stamp='20260101T000000Z'):
    l = ['BEGIN:VEVENT', f'UID:{uid}', f'DTSTAMP:{stamp}', f'SEQUENCE:{seq}',
         f'DTSTART;TZID=Europe/Lisbon:{inicio:%Y%m%dT%H%M00}', f'DURATION:PT{minutos}M',
         f'SUMMARY:{txt(titulo)}', f'DESCRIPTION:{txt(desc)}']
    if url: l.append(f'URL:{url}')
    l += ['BEGIN:VALARM', 'ACTION:DISPLAY', f'DESCRIPTION:{txt(titulo)}',
          f'TRIGGER:-PT{alarme_min}M' if alarme_min else 'TRIGGER:PT0M', 'END:VALARM', 'END:VEVENT']
    return ''.join(dobrar(x) + '\r\n' for x in l)

def quintas(hoje, antes=2, depois=6):
    q = hoje + dt.timedelta(days=(3 - hoje.weekday()) % 7)
    return [q + dt.timedelta(weeks=i) for i in range(-antes, depois)]

def calendario(res, hoje):
    ev = []
    for q in quintas(hoje):
        k = q.isoformat(); r = res.get(k) or {}
        tema = r.get('tema') or ('broadcast' if q.day <= 7 else None)
        seq = int(r.get('v') or 0)
        stamp = dt.datetime.fromtimestamp((r.get('t') or 0) / 1000 or 1767225600, dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        if tema == 'skip' or (q < hoje and not r):
            continue
        dia = dt.date.fromisoformat(r['dia']) if r.get('dia') else q
        hh, mm = map(int, (r.get('hora') or '20:30').split(':'))
        inicio = dt.datetime(dia.year, dia.month, dia.day, hh, mm)
        if tema == 'broadcast':
            titulo, url, tipo = BROADCAST[0], BROADCAST[1], ''
        elif tema in TEMAS:
            titulo, url, tipo = r.get('titulo') or 'Matéria da semana', r.get('url') or '', TEMAS[tema]
        else:
            titulo, url, tipo = None, None, None
        # sexta-feira anterior: quiz (só nas semanas com quiz)
        if not (r.get('tema') in ('broadcast',) or (q.day <= 7 and not r)):
            sx = q - dt.timedelta(days=6)
            ev.append(evento(f'quiz-{k}@estudo-familia', dt.datetime(sx.year, sx.month, sx.day, 20, 0), 15,
                             'Quiz do estudo em família', 'Abram a app Estudo em Família e respondam ao quiz da semana.', 0, seq=0))
        # véspera às 9:00
        v = dia - dt.timedelta(days=1); hora_txt = f'{hh:02d}:{mm:02d}'
        if titulo:
            t1 = f'Amanhã há estudo: {titulo}'
            d1 = (f'Amanhã às {hora_txt} — {tipo + ": " if tipo else ""}{titulo}\n{url}\n\n'
                  'Há alguma alteração? Abram a app › Alterar esta semana.')
        else:
            t1 = 'Amanhã há estudo em família'
            d1 = f'Amanhã às {hora_txt}. Ainda falta escolher a matéria: respondam ao quiz ou abram a app › Alterar esta semana.'
        ev.append(evento(f'vespera-{k}@estudo-familia', dt.datetime(v.year, v.month, v.day, 9, 0), 15, t1, d1, 0, url, seq, stamp))
        # o estudo
        ev.append(evento(f'estudo-{k}@estudo-familia', inicio, 60, 'Estudo em família' + (f' — {titulo}' if titulo else ''),
                         (f'{tipo}\n' if tipo else '') + (f'{titulo}\n{url}' if titulo else 'Matéria por escolher na app.'), 30, url, seq, stamp))
    return ('BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Estudo em Familia//PT\r\nCALSCALE:GREGORIAN\r\nMETHOD:PUBLISH\r\n'
            'X-WR-CALNAME:Estudo em Família\r\nX-WR-TIMEZONE:Europe/Lisbon\r\nREFRESH-INTERVAL;VALUE=DURATION:PT1H\r\n'
            'X-PUBLISHED-TTL:PT1H\r\n' + VTZ + ''.join(ev) + 'END:VCALENDAR\r\n')

# ───────────────────────── 2) matérias novas do jw.org ─────────────────────────
UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15'
SEMENTES = [  # (página com listas de artigos, tema por omissão ou None para classificar pelo título)
    ('https://www.jw.org/pt-pt/ensinos-biblicos/familia/', 'casal'),
    ('https://www.jw.org/pt/biblioteca/series/familia/', 'casal'),
    ('https://www.jw.org/pt-pt/ensinos-biblicos/paz-felicidade/saude-fisica-mental/', 'necessidades'),
    ('https://www.jw.org/pt-pt/ensinos-biblicos/paz-felicidade/', None),
    ('https://www.jw.org/pt-pt/novidades/', None),
    ('https://www.jw.org/pt-pt/biblioteca/revistas/', None),
]
PALAVRAS = {
    'pregacao': {'pregar': 'zelo', 'pregação': 'zelo', 'ministério': 'metodo', 'discípul': 'metodo', 'testemunho': 'coragem',
                 'evangeliz': 'zelo', 'território': 'territorio', 'revisita': 'metodo', 'boas novas': 'zelo', 'coragem': 'coragem',
                 'medo': 'medo', 'zelo': 'zelo', 'alegria': 'alegria', 'desanim': 'desanimo', 'ensinar': 'metodo'},
    'casal': {'casamento': 'uniao', 'casal': 'uniao', 'cônjuge': 'respeito', 'marido': 'respeito', 'esposa': 'respeito',
              'família': 'uniao', 'perdo': 'perdao', 'desculpa': 'perdao', 'comunica': 'comunicacao', 'discuss': 'desentendimento',
              'respeito': 'respeito', 'carinho': 'valorizado', 'amor': 'amor', 'paz': 'paz', 'sogros': 'familia', 'compromisso': 'compromisso'},
    'necessidades': {'saúde': 'saude', 'doença': 'saude', 'ansiedade': 'stress', 'stress': 'stress', 'estresse': 'stress',
                     'preocupa': 'preocupacoes', 'cansaço': 'cansaco', 'esgotamento': 'cansaco', 'depressão': 'stress',
                     'dinheiro': 'preocupacoes', 'finanças': 'preocupacoes', 'trabalho': 'tempo', 'tempo': 'tempo',
                     'solidão': 'solidao', 'isolamento': 'solidao', 'luto': 'solidao', 'idosos': 'familia', 'oração': 'oracao',
                     'leitura da bíblia': 'estudo', 'estudo pessoal': 'estudo'},
}
EXCLUIR = ('/ajuda-online/', '/noticias/', '/notícias/', '/videos/', '/musicas/', '/criancas/', '/crianças/', '/pesquisa/',
           '/adolescentes/', '/jovens/', 'filhos', '/novidades/', '/quem-somos/', '/donativos', '/login', '/sitemap', '#', '?', '/biblioteca/biblia/')

def buscar(url):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Language': 'pt-PT,pt;q=0.9'})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read().decode('utf-8', 'replace')

def meta(h, prop):
    m = re.search(r'<meta[^>]+(?:property|name)=["\']' + re.escape(prop) + r'["\'][^>]*content=["\']([^"\']*)', h, re.I) or \
        re.search(r'<meta[^>]+content=["\']([^"\']*)["\'][^>]*(?:property|name)=["\']' + re.escape(prop), h, re.I)
    return html.unescape(m.group(1)).strip() if m else ''

def links(h, pagina):
    base = urllib.parse.urlparse(pagina)
    out = []
    for href in re.findall(r'<a[^>]+href=["\']([^"\']+)["\']', h, re.I):
        u = urllib.parse.urljoin(pagina, html.unescape(href))
        p = urllib.parse.urlparse(u)
        if p.netloc not in ('www.jw.org', 'jw.org') or p.query or p.fragment: continue
        path = p.path if p.path.endswith('/') else p.path + '/'
        if not re.match(r'^/pt(-pt)?/', path): continue
        if any(x in path for x in EXCLUIR): continue
        if path == base.path or not path.startswith(('/pt-pt/ensinos-biblicos/', '/pt/ensinos-biblicos/', '/pt-pt/biblioteca/', '/pt/biblioteca/')): continue
        if path.count('/') < 5: continue   # demasiado curto para ser um artigo
        u = f'https://www.jw.org{path}'
        if u not in out: out.append(u)
    return out

def classificar(texto, tema_omissao):
    t = texto.lower(); pont = {}; tags = {}
    for tema, mapa in PALAVRAS.items():
        for palavra, tag in mapa.items():
            if palavra in t:
                pont[tema] = pont.get(tema, 0) + 1; tags.setdefault(tema, set()).add(tag)
    if tema_omissao: pont[tema_omissao] = pont.get(tema_omissao, 0) + 2
    if not pont: return None, []
    tema = max(pont, key=lambda k: (pont[k], k == tema_omissao))
    if not tema_omissao and pont[tema] < 1: return None, []
    return tema, sorted(tags.get(tema, set())) or ['uniao' if tema == 'casal' else 'zelo' if tema == 'pregacao' else 'stress']

def limpar_titulo(t):
    t = re.split(r'\s+[|–—-]\s+(JW\.ORG|Artigos|Testemunhas)', t)[0]
    return t.strip()

def novas_materias(dados, conhecidas, por_tema=3, max_paginas=70):
    """Percorre as páginas-lista do jw.org; cada link é aberto e, se for outra lista, entra na fila;
    se for um artigo, é classificado pelo título/descrição e guardado (no máximo `por_tema` por semana)."""
    vistos = set(dados.get('vistos', [])); novas = {k: 0 for k in TEMAS}; pedidos = 0
    listas = [(u, t, 0) for u, t in SEMENTES]; cands = []; abertas = set()
    def abrir_pagina(u):
        nonlocal pedidos
        pedidos += 1; h = buscar(u); time.sleep(1.2); return h
    while (listas or cands) and pedidos < max_paginas and not all(n >= por_tema for n in novas.values()):
        if listas:
            url, tema_om, prof = listas.pop(0)
            if url in abertas: continue
            abertas.add(url)
            try: h = abrir_pagina(url)
            except Exception as e: print('falhou', url, e); continue
            for u in links(h, url):
                if u not in conhecidas and u not in vistos and u not in abertas and all(u != c[0] for c in cands):
                    cands.append((u, tema_om, prof))
            continue
        u, tema_om, prof = cands.pop(0)
        try: h = abrir_pagina(u)
        except Exception as e: print('falhou', u, e); continue
        bruto = meta(h, 'og:title') or (re.search(r'<title>(.*?)</title>', h, re.S | re.I) or [None, ''])[1]
        filhos = links(h, u)
        if ('Artigos' in bruto or len(filhos) > 25 or re.search(r'/revistas/[^/]+/$', u)) and prof < 2:
            for f in filhos:                                   # é uma página-lista: os artigos dela entram na fila
                if f not in conhecidas and f not in vistos and f not in abertas and all(f != c[0] for c in cands):
                    cands.append((f, tema_om, prof + 1))
            abertas.add(u); continue
        abertas.add(u); vistos.add(u)
        titulo = limpar_titulo(html.unescape(bruto))
        desc = meta(h, 'og:description') or meta(h, 'description')
        if not titulo or len(titulo) < 6: continue
        tema, tags = classificar(titulo + ' ' + desc + ' ' + u.replace('-', ' '), tema_om)
        if not tema or novas[tema] >= por_tema: continue
        dados['materias'].append({'id': 'a' + hashlib.sha1(u.encode()).hexdigest()[:8], 'tema': tema, 'tags': tags,
                                  'tipo': 'jw.org · nova', 'titulo': titulo, 'url': u, 'adicionada': dt.date.today().isoformat()})
        conhecidas.add(u); novas[tema] += 1
        print('nova', tema, titulo)
    dados['vistos'] = sorted(vistos)[-3000:]
    return novas

def main():
    hoje = dt.datetime.now(LX).date()
    # 1) calendário
    try:
        res = ler_resultados()
        ics = calendario(res, hoje)
        cal = os.path.join(RAIZ, 'calendario.ics')
        antigo = open(cal, encoding='utf-8').read() if os.path.exists(cal) else ''
        if ics != antigo:
            open(cal, 'w', encoding='utf-8', newline='').write(ics); print('calendário atualizado')
    except Exception as e:
        print('calendário: erro', e)
    # 2) matérias novas (uma vez por semana, ou se pedido à mão)
    mf = os.path.join(RAIZ, 'materias.json')
    dados = json.load(open(mf, encoding='utf-8')) if os.path.exists(mf) else {}
    dados.setdefault('materias', []); dados.setdefault('vistos', [])
    semana = f'{hoje.isocalendar()[0]}-S{hoje.isocalendar()[1]:02d}'
    if dados.get('semana') != semana or os.environ.get('FORCAR_MATERIAS'):
        conhecidas = set(re.findall(r"url:'([^']+)'", open(os.path.join(RAIZ, 'biblioteca.js'), encoding='utf-8').read()))
        conhecidas |= {m['url'] for m in dados['materias']}
        try: print('novas:', novas_materias(dados, conhecidas))
        except Exception as e: print('matérias: erro', e)
        dados['semana'] = semana; dados['atualizado'] = hoje.isoformat()
        json.dump(dados, open(mf, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

if __name__ == '__main__':
    main()
