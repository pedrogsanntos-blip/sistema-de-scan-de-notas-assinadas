"""Le os campos do recibo. Todo campo precisa de uma segunda confirmacao."""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

from . import assinatura, imagem, ocr

RE_DOC = re.compile(r"[0-9A-Z]{2}\.[0-9A-Z]{3}\.[0-9A-Z]{3}/[0-9A-Z]{4}-\d{2}|\d{3}\.\d{3}\.\d{3}-\d{2}")
RE_VALOR = re.compile(r"-?\d{1,3}(?:[.,]?\d{3})*[.,]\d{2}(?!\d)")
RE_NUM = re.compile(r"(?<!\d)\d{10}(?!\d)")
RE_DATA = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
RE_TEL = re.compile(r"\(?(\d{2})\)?\s*(\d{4,5})\s*-\s*(\d{4})(?!\d)")
RE_PAG = re.compile(r"PAGINA\s*(\d+)\s*DE\s*(\d+)")


@dataclass
class Pagina:
    tipo: str = ""
    numero: str = ""
    cliente: str = ""
    doc: str = ""
    total: int | None = None
    data: date | None = None
    pagina: int | None = None
    de: int | None = None
    assinatura: str = ""
    giro: int = 0
    branca: bool = False
    confirmado: set = field(default_factory=set)   # campos lidos duas vezes com o mesmo resultado
    motivos: list = field(default_factory=list)
    telefone: str = ""
    email: str = ""
    endereco: str = ""
    pagina_deduzida: bool = False


def simples(s):
    s = unicodedata.normalize("NFKD", s.upper())
    return "".join(c for c in s if not unicodedata.combining(c))


def parecido(a, b):
    a, b = (re.sub(r"[^A-Z0-9]", "", simples(x)) for x in (a, b))
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def doc_valido(doc):
    d = re.sub(r"[^0-9A-Z]", "", doc)
    if len(set(d)) == 1:
        return False
    v = [ord(c) - 48 for c in d]
    if len(d) == 11 and d.isdigit():
        for n in (9, 10):
            if (sum(v[i] * (n + 1 - i) for i in range(n)) * 10 % 11) % 10 != v[n]:
                return False
        return True
    if len(d) == 14:
        for n in (12, 13):
            pesos = [(n - 1 - i) % 8 + 2 for i in range(n)]
            r = sum(a * b for a, b in zip(v, pesos)) % 11
            if (0 if r < 2 else 11 - r) != v[n]:
                return False
        return True
    return False


def centavos(s):
    m = RE_VALOR.search(s.replace(" ", ""))
    if not m:
        return None
    n = int(re.sub(r"\D", "", m[0]))
    return -n if m[0].startswith("-") else n


def em_linhas(palavras):
    linhas = []
    for p in sorted(palavras, key=lambda p: p.cy):
        for l in linhas[-3:]:
            if abs(l[0].cy - p.cy) < 14:
                l.append(p)
                break
        else:
            linhas.append([p])
    return [sorted(l, key=lambda p: p.x) for l in linhas]


def texto(linha):
    return " ".join(p.texto for p in linha)


PISTAS = {"A": ["CLIENTE", "REFERENCIA ENDERECO", "TOTAIS DE SERVICOS", "VALORES", "QTD DE PARCELAS"],
          "B": ["DESTINATARIO", "NOME FANTASIA", "OBSERVACOES", "CRIACAO", "VALOR FRETE"]}


def _pistas(linhas):
    tudo = simples("\n".join(texto(l) for l in linhas))
    return {t: sum(bool(re.search(rf"\b{p}\b", tudo)) for p in ps) for t, ps in PISTAS.items()}, "RECIBO DE VENDA" in tudo


CAMPOS = ("numero", "cliente", "doc", "total", "data")


def ler_pagina(original):
    """Recebe a imagem de uma folha e devolve os campos encontrados."""
    if imagem.em_branco(original):
        return Pagina(branca=True)
    original = imagem.sem_riscos(original)
    p = _ler(original)
    if not p.motivos and p.confirmado >= set(CAMPOS) and p.pagina and not p.pagina_deduzida:
        return p
    # scan fraco (letra falhada, preto e branco puro): le de novo com o traco reforcado e compara
    q = _ler(imagem.reforcar(original))
    return p if q.motivos else q if p.motivos else _combinar(p, q)


def _combinar(p, q):
    """Duas leituras da mesma folha: o que coincide fica confirmado; o que diverge, nao."""
    for c in CAMPOS:
        a, b = getattr(p, c), getattr(q, c)
        vazio = (None, "")
        if b in vazio:
            continue
        if a in vazio:
            setattr(p, c, b)
            if c in q.confirmado:
                p.confirmado.add(c)
        elif a == b:
            if c != "doc":
                p.confirmado.add(c)
        elif c in q.confirmado and c not in p.confirmado:
            setattr(p, c, b)
            p.confirmado.add(c)
        elif c in p.confirmado and c in q.confirmado:
            p.confirmado.discard(c)
    for c in ("tipo", "telefone", "email", "endereco"):
        setattr(p, c, getattr(p, c) or getattr(q, c))
    if q.pagina and (not p.pagina or p.pagina_deduzida and not q.pagina_deduzida):
        p.pagina, p.de, p.pagina_deduzida = q.pagina, q.de, q.pagina_deduzida
    if p.assinatura != q.assinatura:
        p.assinatura = assinatura.DUVIDA if assinatura.DUVIDA in (p.assinatura, q.assinatura) or p.giro != q.giro else assinatura.ASSINADA
    return p


def _ler(original):
    melhor = None
    giros = (0, 180) if original.shape[0] >= original.shape[1] else (90, 270)
    for giro in giros:
        img = imagem.endireitar(imagem.girar(original, giro))
        limpa = imagem.sem_linhas(img)
        palavras = [p for p in ocr.palavras(limpa) if re.search(r"\w", p.texto) or p.texto in "&-" and p.conf >= 60]
        linhas = em_linhas(palavras)
        pistas, titulo = _pistas(linhas)
        nota = max(pistas.values()) + 2 * titulo
        if melhor is None or nota > melhor[0]:
            melhor = (nota, giro, img, limpa, linhas, pistas, titulo)
        if nota >= 3:
            break
    nota, giro, img, limpa, linhas, pistas, titulo = melhor
    if nota < 2:
        return Pagina(motivos=["Folha não reconhecida como recibo de venda"])
    p = Pagina(giro=giro)
    if pistas["A"] != pistas["B"]:
        p.tipo = max(pistas, key=pistas.get)
    _numero(p, limpa, linhas)
    _data(p, limpa, linhas)
    _cliente(p, limpa, linhas)
    _total(p, limpa, linhas)
    _paginacao(p, limpa, linhas)
    p.assinatura = assinatura.verificar(img, [w for l in linhas for w in l])
    if not p.pagina and p.cliente and p.total is not None and assinatura.achar_linha(imagem.tinta(img)):
        # tem o cliente no topo, o total e a linha de assinatura: a nota esta inteira nesta folha
        p.pagina = p.de = 1
        p.pagina_deduzida = True
    return p


def _paginacao(p, img, linhas):
    for l in linhas:
        i = next((i for i, w in enumerate(l) if parecido(w.texto, "PAGINA") > .8), None)
        if i is None:
            continue
        g = l[i:]
        lidos = texto(g), ocr.reler(img, g[0].x, min(w.y for w in g), g[-1].x1 + 20, max(w.y1 for w in g))
        for s in lidos:
            m = RE_PAG.search(simples(s))
            if m and 1 <= int(m[1]) <= int(m[2]) <= 30:
                p.pagina, p.de = int(m[1]), int(m[2])
                return
        if any(re.search(r"\bDE\s*1$", simples(s).strip()) for s in lidos):
            p.pagina = p.de = 1      # "Pagina ? de 1" so pode ser 1 de 1
        return


def _numero(p, img, linhas):
    _procurar_numero(p, img, linhas)
    if not p.numero:      # a moldura tracejada as vezes esconde o numero: olha so o canto
        alt, larg = img.shape
        x, y = int(larg * .7), int(alt * .035)
        canto = ocr.palavras(img[y:int(alt * .1), x:], 11)
        for w in canto:
            w.x += x
            w.y += y
        _procurar_numero(p, img, em_linhas(canto))


def _procurar_numero(p, img, linhas):
    alt = img.shape[0]
    for l in linhas:
        if l[0].y > alt * .16:
            break
        for i, w in enumerate(l):
            if i + 1 < len(l) and l[i + 1].x - w.x1 < 14 and re.fullmatch(r"\d+", w.texto + l[i + 1].texto):
                n = l[i + 1]      # numero partido em dois pedacos
                w = ocr.Palavra(w.texto + n.texto, w.x, min(w.y, n.y), n.x1 - w.x, max(w.y1, n.y1) - min(w.y, n.y), min(w.conf, n.conf))
            m = RE_NUM.search(w.texto)
            if m and w.x > img.shape[1] * .55:
                p.numero = m[0]
                if re.sub(r"\D", "", ocr.reler(img, w.x - 10, w.y, w.x1 + 10, w.y1, 6)) == p.numero:
                    p.confirmado.add("numero")
                return


def _ler_data(s):
    m = RE_DATA.search(s.replace(" ", ""))
    if not m:
        return None
    try:
        return date(int(m[3]), int(m[2]), int(m[1]))
    except ValueError:
        return None


def _data(p, img, linhas):
    topo = [l for l in linhas if l[0].y < img.shape[0] * .16]
    alvo = None
    if p.tipo == "B":
        for l in topo:
            for i, w in enumerate(l):
                if parecido(w.texto, "CRIACAO") > .7 and not alvo:
                    alvo = l[i + 1:]
        if not alvo or not _ler_data(texto(alvo)):
            # sem "Criacao" legivel: a "Confirmacao" fica como sugestao, para uma pessoa conferir
            for l in topo[::-1]:
                resto = [w for w in l if w.x > img.shape[1] * .72]
                if parecido(l[-3].texto if len(l) > 2 else l[0].texto, "CONFIRMACAO") > .7 and _ler_data(texto(resto)):
                    p.data = _ler_data(texto(resto))
            return
    elif p.tipo == "A":
        for l in topo:
            alvo = [w for w in l if w.x > img.shape[1] * .7 and RE_DATA.search(w.texto)]
            if alvo:
                break
    if not alvo:
        return
    p.data = _ler_data(texto(alvo))
    if p.data:
        w = next((w for w in alvo if RE_DATA.search(w.texto)), alvo[0])
        if _ler_data(ocr.reler(img, w.x - 6, w.y, w.x1 + 6, w.y1)) == p.data:
            p.confirmado.add("data")
        hoje = datetime.now().date()
        if not hoje - timedelta(days=400) <= p.data <= hoje + timedelta(days=1):
            p.confirmado.discard("data")


def _cliente(p, img, linhas):
    alt, larg = img.shape
    ini = next((i for i, l in enumerate(linhas) if alt * .1 < l[0].y < alt * .3 and "SOCIAL" in simples(texto(l))
                or alt * .1 < l[0].y < alt * .3 and "NOME/RAZ" in simples(texto(l))), None)
    if ini is None:
        return
    rot = linhas[ini]
    fim = next((l[0].y for l in linhas[ini + 1:] if parecido(l[0].texto, "EMAIL") > .75), rot[0].y1 + 130)
    # a coluna do nome termina onde comeca o proximo titulo
    titulos = [w for l in linhas for w in l if abs(w.cy - rot[0].cy) < 25 and w.x > larg * .3
               and re.search(r"CNPJ|CPF|^NOME", simples(w.texto))]
    limite = min((w.x for w in titulos), default=larg * (.40 if p.tipo == "B" else .78)) - 8
    corpo = [l for l in linhas[ini + 1:] if l[0].y < fim - 4 and l[0].y > rot[0].y1 - 6]
    nomes = [w for l in corpo for w in l if w.x < limite]
    p.cliente = " ".join(w.texto for w in nomes).strip(" |_-.,:")
    m = RE_DOC.search("\n".join(texto([w for w in l if w.x > larg * .6]).upper() for l in corpo + [rot]))
    # o documento aparece duas vezes: no topo e embaixo da linha de assinatura
    m2 = RE_DOC.search("\n".join(texto(l).upper() for l in linhas if l[0].y > alt * .4))
    achados = [d[0] for d in (m, m2) if d]
    validos = {d for d in achados if doc_valido(d)}
    p.doc = min(validos) if len(validos) == 1 else achados[0] if achados else ""
    if len(validos) == 1:
        p.confirmado.add("doc")
    _contatos(p, linhas, rot[0].y1, larg)
    if not p.cliente:
        return
    # confirmacao: nome repetido embaixo da linha de assinatura
    for l in linhas:
        if l[0].y > alt * .4 and parecido(texto(l), p.cliente) >= .93:
            p.confirmado.add("cliente")
            return
    partes = [ocr.reler(img, min(w.x for w in g), min(w.y for w in g), max(w.x1 for w in g), max(w.y1 for w in g)) for g in em_linhas(nomes)]
    if parecido(" ".join(partes), p.cliente) >= .97:
        p.confirmado.add("cliente")


def _contatos(p, linhas, topo, larg):
    """Telefone, email e endereco: ajudam a reconhecer o cliente quando o nome ou o CNPJ falham."""
    area = []
    for l in linhas:
        if l[0].y > topo + 480 or parecido(texto(l[:3]), "DADOS DO PRODUTO") > .7:
            break
        if l[0].y > topo:
            area.append(l)
    for i, l in enumerate(area):
        m = RE_TEL.search(texto([w for w in l if w.x > larg * .6]))
        if m and not p.telefone:
            p.telefone = f"({m[1]}) {m[2]}-{m[3]}"
        for rotulo, campo in (("EMAIL", "email"), ("ENDERECO", "endereco")):
            if not getattr(p, campo) and parecido(l[0].texto, rotulo) > .75:
                abaixo = next((a for a in area[i + 1:i + 3] if a[0].x < larg * .3), [])
                s = texto([w for w in abaixo if w.x < larg * .62])
                if parecido(s, "ENDERECO") < .75 and parecido(s, "REFERENCIA ENDERECO") < .75:
                    setattr(p, campo, s.strip(" |_-"))


def _total(p, img, linhas):
    larg, alt = img.shape[1], img.shape[0]
    totais, formas, troco = [], None, None
    for l in linhas:
        if l[0].y < alt * .28:
            continue
        s = simples(texto(l))
        valores = [w for w in l if RE_VALOR.search(w.texto) and w.x > larg * .8]
        rotulo = re.sub(r"[^A-Z ]", "", simples(" ".join(w.texto for w in l if w.x < larg * .88 and w not in valores))).strip()
        v = centavos(valores[-1].texto) if valores else None
        if v is None:
            continue
        if re.search(r"\bTOTAL$", rotulo) and "MERC" not in rotulo:
            totais.append((v, valores[-1]))
        elif "FORMAS DE PAG" in s:
            formas = v
        elif "TROCO" in s:
            troco = v
    pago = formas - (troco or 0) if formas is not None else None
    if totais:
        p.total, w = totais[0]
        if any(v != p.total for v, _ in totais[1:]):
            return
        if pago == p.total or len(totais) > 1 or centavos(ocr.reler(img, w.x, w.y, w.x1, w.y1)) == p.total:
            p.confirmado.add("total")
        if pago is not None and pago != p.total:
            p.confirmado.discard("total")
    elif pago is not None:
        p.total = pago
