"""Decide se ha escrita a mao na linha de assinatura."""
import cv2
import numpy as np

from .imagem import MM, linhas_horizontais, tinta, tracos_falhados

ASSINADA, NAO_ASSINADA, DUVIDA = "ASSINADA", "NAO ASSINADA", "DUVIDA"


def achar_linha(mascara):
    """Linha de assinatura: centralizada, com cerca de 40% da folha. Devolve (x0, x1, y) ou None."""
    alt, larg = mascara.shape
    h = linhas_horizontais(mascara, 60) | tracos_falhados(mascara, "h")
    # une falhas causadas pela caneta ou por impressao fraca
    h = cv2.morphologyEx(cv2.dilate(h, np.ones((5, 1), "uint8")), cv2.MORPH_CLOSE, np.ones((1, 90), "uint8"))
    n, _, st, _ = cv2.connectedComponentsWithStats(h)
    achadas = []
    for x, y, l, a, _ in st[1:n]:
        if y > alt * .35 and .33 < l / larg < .48 and abs((x + l / 2) / larg - .5) < .06 and a < 40:
            achadas.append((int(x), int(x + l), int(y + a / 2)))
    return max(achadas, key=lambda v: v[2]) if achadas else None


def _escrita(m):
    """Remove poeira e riscos retos do scanner; devolve (largura, altura, pixels) da escrita em mm e px."""
    n, _, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    colunas, ys, area = np.zeros(m.shape[1], bool), [], 0
    for x, y, l, a, px in st[1:n]:
        if px < 25 or max(l, a) < 1.2 * MM:
            continue
        if l < 2 * MM and a > 8 * MM:       # risco do vidro numa folha que entrou torta
            continue
        colunas[x:x + l] = True; ys += [y, y + a]; area += int(px)
    if not ys:
        return 0.0, 0.0, 0
    # largura realmente ocupada: duas sujeirinhas distantes nao somam uma assinatura
    return float(colunas.sum() / MM), float((max(ys) - min(ys)) / MM), area


def _vestigio(m):
    """Pixels de tinta soltos, sem contar riscos do vidro nem poeira isolada."""
    n, _, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    px = [int(p) for x, y, l, a, p in st[1:n] if p >= 3 and not (l < MM and a > 3 * l and a > 2 * MM)]
    return sum(px) if len(px) >= 3 else 0


def _ondulada(m):
    """A linha impressa tem borda reta; caneta por cima dela faz a borda subir em alguns pontos."""
    alturas = np.where(m.any(axis=0), m.shape[0] - np.argmax(m > 0, axis=0), 0)
    return np.count_nonzero(alturas > np.median(alturas) + 4) >= 12


def verificar(img, palavras):
    m = tinta(img)
    linha = achar_linha(m)
    if linha is None:
        return DUVIDA
    x0, x1, y = linha
    alt, larg = m.shape
    # riscos que atravessam a folha toda sao sujeira do vidro
    colunas = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((int(alt * .12), 1), "uint8"))
    risco = bool(colunas[y:, int(larg * .3):int(larg * .7)].any())
    m = m.copy()
    m[cv2.dilate(colunas, np.ones((1, 9), "uint8")) > 0] = 0
    e, d = max(0, int(x0 - 12 * MM)), min(larg, int(x1 + 12 * MM))
    topo = inicio = int(y - 22 * MM)
    # restos de moldura: tracos retos com mais de 25 mm nao sao escrita
    retas = cv2.dilate(linhas_horizontais(m[max(0, topo):y - 7], int(25 * MM)), np.ones((9, 5), "uint8"))
    # a area comeca abaixo da ultima moldura ou texto impresso acima da linha
    faixa = linhas_horizontais(m[max(0, topo):y - int(2 * MM)], int(.55 * larg))
    ys = np.flatnonzero(faixa.any(axis=1))
    if len(ys):
        topo = max(0, topo) + int(ys[-1]) + 5
    m[max(0, inicio):y - 7][retas > 0] = 0
    for p in palavras:
        if topo - 10 < p.y and p.y1 < y - 1.5 * MM and p.conf >= 60 and p.a < 5 * MM and len(p.texto) >= 3 and _impressa(p, palavras, x0, x1):
            topo = max(topo, p.y1 + 4)
    zona = m[max(0, topo):max(0, y - 7), e:d]
    lg, at, px = _escrita(zona) if zona.shape[0] > 10 else (0.0, 0.0, 0)
    if lg >= 12 and at >= 2 and px >= 700:
        # se o que ha ali e texto impresso bem legivel, uma pessoa decide
        for p in palavras:
            if p.conf >= 80 and len(p.texto) >= 2 and p.a < 5 * MM and p.y1 > max(0, topo) and p.y < y - 7:
                t = max(0, topo)
                cv2.rectangle(zona, (max(0, p.x - e - 6), max(0, p.y - t - 6)), (max(0, p.x1 - e + 6), max(0, p.y1 - t + 6)), 0, -1)
        lg, at, px = _escrita(zona)
        return ASSINADA if lg >= 12 and at >= 2 and px >= 700 else DUVIDA
    if px >= 60:
        return DUVIDA
    if zona.shape[0] > 10 and (_vestigio(zona) >= 45 or _ondulada(m[max(0, y - 22):y + 1, x0 + 20:x1 - 20])):
        return DUVIDA       # caneta clara quase apagada pelo scanner, ou rubrica colada na linha
    # nada acima da linha: sera que assinaram embaixo, fora do lugar?
    if _no_rodape(m, palavras, y):
        return ASSINADA
    fim = min(alt, int(y + 62 * MM))
    baixo = _sem_impressos(m, palavras, y + 7, fim, 0 if risco else 30)[:, e:d]
    lg, at, px = _escrita(baixo)
    if lg < 8 or px < 500:
        return NAO_ASSINADA
    # letra impressa falhada tem no maximo 3 mm; escrita a mao passa disso
    return DUVIDA if _maior_traco(baixo) >= 3.6 * MM else NAO_ASSINADA


def _sem_impressos(m, palavras, y0, y1, conf):
    """Recorte de y0 a y1 sem as linhas retas e sem as palavras impressas."""
    r = m[y0:y1].copy()
    retas = linhas_horizontais(r, int(25 * MM)) | tracos_falhados(r, "h")
    r[cv2.dilate(retas, np.ones((7, 5), "uint8")) > 0] = 0
    for p in palavras:
        if p.conf >= conf and p.a < 4.2 * MM and p.y1 > y0 and p.y < y1:
            cv2.rectangle(r, (max(0, p.x - 8), max(0, p.y - y0 - 8)), (p.x1 + 8, max(0, p.y1 - y0 + 8)), 0, -1)
    return r


def _maior_traco(m):
    n, _, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    return max((int(a) for x, y, l, a, _ in st[1:n] if not (l < MM and a > 3 * l or l < 2 * MM and a > 8 * MM)), default=0)


def _no_rodape(m, palavras, y):
    """Muita gente assina na linha do 'Obrigado e volte sempre', no fim da folha."""
    alt, larg = m.shape
    ini = int(y + 20 * MM)
    if ini >= alt - 50:
        return False
    h = linhas_horizontais(m[ini:], 60) | tracos_falhados(m[ini:], "h")
    h = cv2.morphologyEx(cv2.dilate(h, np.ones((5, 1), "uint8")), cv2.MORPH_CLOSE, np.ones((1, 120), "uint8"))
    n, _, st, _ = cv2.connectedComponentsWithStats(h)
    ys = [int(t + a / 2) + ini for _, t, l, a, _ in st[1:n] if l > .6 * larg and a < 60]
    if not ys:
        return False
    base = min(ys)
    y0, y1 = max(ini - int(4 * MM), int(base - 16 * MM)), min(alt, int(base + 9 * MM))
    r = _sem_impressos(m, palavras, y0, y1, 50)[:, int(.08 * larg):int(.95 * larg)]
    lg, at, px = _escrita(r)
    # precisa encostar na linha: um recado solto no rodape nao e assinatura
    perto = np.count_nonzero(r[max(0, base - y0 - int(4 * MM)):base - y0 + int(4 * MM)])
    return lg >= 18 and px >= 1000 and _maior_traco(r) >= 4.2 * MM and perto >= 300


def _impressa(p, palavras, x0, x1):
    """Texto impresso faz parte de uma frase que comeca na margem, fora da area da assinatura."""
    vizinhas = [q for q in palavras if abs(q.cy - p.cy) < 12 and q.conf >= 60]
    return min(q.x for q in vizinhas) < x0 - 25 * MM
