"""Parse PROCESSO DE QUESITOS.docx → golden.json.

Estratégia em 2 passos:
  1. Segmentar paras em REGIONS por (proc, party, block_header)
  2. Processar cada region detectando MODO (numbered/unnumbered) por look-ahead
"""
import re, html, json

with open('/tmp/qdoc.xml', encoding='utf-8') as f:
    xml = f.read()

raw_paras = []
for p in re.split(r'</w:p>', xml):
    parts = re.findall(r'<w:t[^>]*>([^<]*)</w:t>', p)
    if parts:
        text = html.unescape(''.join(parts)).strip()
        if text:
            raw_paras.append(text)

PROC_RE = re.compile(r'(\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4})')
# Standalone party header: ENTIRE line (or party + immediate block-like header)
# NÃO matchar "Reclamante não recebia..." (continuação de item)
PARTY_STANDALONE_RE = re.compile(
    r'^(RECLAMANTE|Reclamante|RECLAMADA|Reclamada|Reclammada|JU[IÍ]Z[OA]|Ju[ií]zo)\s*[:\-]?\s*$'
)
# Party joined to block header: "ReclamanteQUESITOS INSALUBRIDADE"
PARTY_BLOCK_JOINED_RE = re.compile(
    r'^(RECLAMANTE|Reclamante|RECLAMADA|Reclamada|Reclammada|JU[IÍ]Z[OA]|Ju[ií]zo)(QUESITOS|COM\s+RELA|SOBRE|APRESENTA[ÇC][ÃA]O)(.*)$',
    re.IGNORECASE
)
BLOCK_RE = re.compile(
    r'^(QUESITOS\b'
    r'|COM\s+RELA[ÇC][ÃA]O\s+AO\s+LOCAL\b'
    r'|SOBRE\s+(?:ALEGAD[AO]\s+)?(?:INSALUBRIDADE|PERICULOSIDADE)'  # SOBRE só se seguido de IN/PER
    r'|APRESENTA[ÇC][ÃA]O\s+DE\s+QUESITOS'
    r'|Quesitos\b)',
    re.IGNORECASE
)
# Item: número + (pontuação OU só espaço) + texto começando com MAIÚSCULA/aspas.
# Cobre: "1. Queira", "1.Informe", "1) Indicar", "01. ", "22 Os", "1 - Quesito"
# Rejeita: "02 da NR" (continuação), "1.486" (decimal), "art. 191" (referência)
ITEM_RE = re.compile(
    r'^\s*(\d{1,3})[\s\.\)\-–]+'
    r'(?=[A-ZÁÉÍÓÚÂÊÔÃÕÇ"\u201c\u201d\(])'  # próximo char é maiúscula, aspas ou (
    r'(.{5,})$'
)
EMPTY_RE = re.compile(r'n[ãa]o\s+existe\s+quesitos?', re.IGNORECASE)

# Pre-process: split joined process numbers and party+header
paras = []
for p in raw_paras:
    m = PROC_RE.search(p)
    if m and m.start() > 0:
        before = p[:m.start()].strip(' -')
        if before:
            paras.append(before)
        paras.append(m.group(0))
        after = p[m.end():].strip()
        if after:
            paras.append(after)
        continue
    paras.append(p)

paras2 = []
for p in paras:
    m = PARTY_BLOCK_JOINED_RE.match(p)
    if m:
        # split: "ReclamanteQUESITOS INSALUBRIDADE" → ["Reclamante", "QUESITOS INSALUBRIDADE"]
        paras2.append(m.group(1))
        paras2.append((m.group(2) + m.group(3)).strip())
    else:
        paras2.append(p)
paras = paras2

def party_normalize(s):
    s = s.lower()
    if s.startswith('reclamante'): return 'reclamante'
    if s.startswith('reclamad') or s.startswith('reclammad'): return 'reclamada'
    if 'juiz' in s: return 'juizo'
    return None

# === Step 1: Segment into regions ===
# Region = list of paras for one (proc, party, block) combo
regions = []  # list of dict {proc, party, block, paras: []}
current = None

def push_current():
    if current and current['paras']:
        regions.append(current)

i = 0
proc = None
party = None
block = None
current = None
for p in paras:
    p = p.strip()
    if not p:
        continue
    if PROC_RE.fullmatch(p):
        push_current()
        proc = p
        party = None
        block = None
        current = None
        # Always create empty entry
        regions.append({'proc': proc, 'party': None, 'block': None, 'paras': []})
        continue
    if EMPTY_RE.search(p):
        continue
    m = PARTY_STANDALONE_RE.match(p)
    if m:
        push_current()
        party = m.group(1)
        block = None
        current = {'proc': proc, 'party': party, 'block': None, 'paras': []}
        continue
    if party and BLOCK_RE.match(p):
        push_current()
        block = p
        current = {'proc': proc, 'party': party, 'block': block, 'paras': []}
        continue
    if current is None and party:
        current = {'proc': proc, 'party': party, 'block': None, 'paras': []}
    if current is not None:
        current['paras'].append(p)
push_current()

# === Step 2: Process each region into items ===
def parse_region(region):
    """Detect mode by look-ahead and emit items."""
    paras = region['paras']
    if not paras:
        return []

    # Look for any line that starts with NUMBER. → numbered mode
    has_numbered = any(ITEM_RE.match(p) for p in paras)
    items = []
    if has_numbered:
        # numbered mode: ignore intro lines BEFORE first numbered item
        started = False
        for p in paras:
            m = ITEM_RE.match(p)
            if m:
                started = True
                items.append({'numero': m.group(1), 'texto': m.group(2).strip()})
            elif started and items:
                # continuation
                items[-1]['texto'] += ' ' + p
            # else: skip intro
    else:
        # unnumbered mode: each para = one item (filter out intros & subitems)
        SUBITEM_LINE = re.compile(r'^[a-zA-Z]\s*[\.\)]\s')
        for p in paras:
            if len(p) < 10:
                continue
            if SUBITEM_LINE.match(p) and items:
                # subitem → append to last
                items[-1]['texto'] += ' ' + p
                continue
            items.append({'numero': '', 'texto': p})
    # Clean
    for idx, it in enumerate(items, 1):
        it['texto'] = re.sub(r'\s+', ' ', it['texto']).strip()
        if not it['numero']:
            it['numero'] = str(idx)
    return items

# === Step 3: Build final structure ===
# Estrutura nova:
# {
#   "1000XXX-XX...": {
#     "reclamante": [items...],         # flat (geralmente 1 reclamante só)
#     "reclamada": [items...],          # flat (todas reclamadas combinadas)
#     "juizo": [items...],
#     "blocos": [                        # blocos individuais para multi-reclamada
#       {"parte": "reclamante|reclamada|juizo",
#        "parte_nome": "",               # preenchido posteriormente via signer match
#        "bloco_idx": 0,                  # ordem do bloco no docx
#        "header": "QUESITOS INSALUBRIDADE",
#        "items": [...]}
#     ],
#     "_meta": {
#       "n_reclamante": 1,
#       "n_reclamada": 1,                # quantos blocos RDA distintos
#     }
#   }
# }
processes = {}
for region in regions:
    proc = region['proc']
    if proc not in processes:
        processes[proc] = {
            'reclamante': [],
            'reclamada': [],
            'juizo': [],
            'blocos': [],
            '_meta': {'n_blocos_reclamante': 0, 'n_blocos_reclamada': 0, 'n_blocos_juizo': 0}
        }
    if not region['party']:
        continue
    pkey = party_normalize(region['party'])
    if not pkey:
        continue
    items = parse_region(region)
    if not items:
        continue
    # Add bloco entry
    processes[proc]['blocos'].append({
        'parte': pkey,
        'parte_nome': '',  # a ser preenchido pelo extrator v2 via signer match
        'bloco_idx': len(processes[proc]['blocos']),
        'header': region['block'] or '',
        'items': [{'numero': it['numero'], 'texto': it['texto']} for it in items],
    })
    processes[proc]['_meta'][f'n_blocos_{pkey}'] += 1
    # Also keep flat per-party list
    for it in items:
        it_copy = dict(it)
        it_copy['bloco'] = region['block'] or ''
        it_copy['bloco_idx'] = len(processes[proc]['blocos']) - 1
        processes[proc][pkey].append(it_copy)

# Print summary
print('=== GOLDEN.JSON SUMMARY ===')
print(f'{"Processo":35} {"RTE":>4} {"RDA":>4} {"JUI":>4} {"blocos":>12}')
print('-' * 65)
for proc in sorted(processes):
    data = processes[proc]
    rte = len(data['reclamante'])
    rda = len(data['reclamada'])
    jui = len(data['juizo'])
    nb_rte = data['_meta']['n_blocos_reclamante']
    nb_rda = data['_meta']['n_blocos_reclamada']
    nb_jui = data['_meta']['n_blocos_juizo']
    blocos_str = f'{nb_rte}+{nb_rda}+{nb_jui}'
    print(f'{proc:35} {rte:>4} {rda:>4} {jui:>4} {blocos_str:>12}')

with open('/tmp/golden.json', 'w', encoding='utf-8') as f:
    json.dump(processes, f, ensure_ascii=False, indent=2)
print('\nSaved /tmp/golden.json')
