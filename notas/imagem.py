"""Transforma os arquivos escaneados em imagens limpas e retas."""
import cv2
import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageSequence

LARGURA = 2480            # folha A4 a 300 dpi
MM = LARGURA / 210        # pixels por milimetro
IMAGENS = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}


def quantas(caminho):
    if caminho.suffix.lower() in IMAGENS:
        with Image.open(caminho) as im:
            return getattr(im, "n_frames", 1)
    pdf = pdfium.PdfDocument(str(caminho))
    try:
        return len(pdf)
    finally:
        pdf.close()


def paginas(caminho, so=None):
    """Gera cada folha em tons de cinza, com largura padrao. `so` limita as folhas."""
    if caminho.suffix.lower() in IMAGENS:
        with Image.open(caminho) as im:
            for i, quadro in enumerate(ImageSequence.Iterator(im)):
                if so is not None and i not in so:
                    continue
                yield _padrao(np.array(quadro.convert("L")))
        return
    pdf = pdfium.PdfDocument(str(caminho))
    try:
        for i in (range(len(pdf)) if so is None else so):
            pagina = pdf[i]
            menor = min(pagina.get_size())
            yield _padrao(np.array(pagina.render(scale=LARGURA / menor).to_pil().convert("L")))
            pagina.close()
    finally:
        pdf.close()


def _padrao(img):
    menor = min(img.shape)
    if menor != LARGURA:
        f = LARGURA / menor
        img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_CUBIC)
    return img


def girar(img, graus):
    return {0: img, 90: cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE), 180: cv2.rotate(img, cv2.ROTATE_180),
            270: cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)}[graus]


def endireitar(img):
    """Corrige a folha torta usando as linhas impressas (ate 10 graus)."""
    p = cv2.resize(img, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    larg = p.shape[1]
    linhas = cv2.HoughLinesP(tinta(p), 1, np.pi / 1800, 200, minLineLength=int(larg * .2), maxLineGap=8)
    if linhas is None:
        return img
    v = linhas.reshape(-1, 4).astype(float)
    ang = np.degrees(np.arctan2(v[:, 3] - v[:, 1], v[:, 2] - v[:, 0]))
    ang = ang[np.abs(ang) < 10]
    if not len(ang) or abs(np.median(ang)) < .05:
        return img
    h, w = img.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), float(np.median(ang)), 1)
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_CUBIC, borderValue=255)


def sem_riscos(img):
    """Apaga riscos de sujeira do vidro: sempre retos e atravessando a folha, antes de endireitar."""
    m = tinta(img)
    h = m.shape[0]
    v = cv2.morphologyEx(cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 1), "uint8")), cv2.MORPH_OPEN, np.ones((h // 5, 1), "uint8"))
    colunas = np.count_nonzero(v, axis=0) > .6 * h      # moldura de tabela nunca chega a isso
    if not colunas.any() or colunas.sum() > 60:
        return img
    alvo = cv2.dilate(colunas.astype("uint8")[None, :], np.ones((1, 7), "uint8"))[0] > 0
    saida = img.copy()
    saida[:, alvo] = int(np.percentile(img, 80))
    return saida


def tinta(img):
    """Mascara do que esta escrito (255) sobre o papel (0)."""
    suave = cv2.GaussianBlur(img, (3, 3), 0)
    papel = float(np.percentile(suave, 80))
    otsu, _ = cv2.threshold(suave, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    limite = min(max(otsu, papel * .6), papel * .82)
    return np.where(suave < limite, 255, 0).astype("uint8")


def em_branco(img):
    m = int(8 * MM)
    miolo = cv2.morphologyEx(tinta(img)[m:-m, m:-m], cv2.MORPH_OPEN, np.ones((3, 3), "uint8"))
    return np.count_nonzero(miolo) < miolo.size * .0002


def linhas_horizontais(mascara, comprimento=130):
    return cv2.morphologyEx(mascara, cv2.MORPH_OPEN, np.ones((1, comprimento), "uint8"))


def linhas_verticais(mascara, altura=75):
    return cv2.morphologyEx(mascara, cv2.MORPH_OPEN, np.ones((altura, 1), "uint8"))


def tracos_falhados(m, eixo):
    """Linhas de tabela que sairam pontilhadas no scan em preto e branco."""
    if eixo == "v":
        return tracos_falhados_h(m.T, 9, 170).T
    return tracos_falhados_h(m, 21, 700)


def tracos_falhados_h(m, junta, longo):
    m = np.ascontiguousarray(m)
    t = cv2.morphologyEx(cv2.dilate(m, np.ones((3, 1), "uint8")), cv2.MORPH_CLOSE, np.ones((1, junta), "uint8"))
    t = cv2.morphologyEx(t, cv2.MORPH_OPEN, np.ones((1, longo), "uint8"))
    n, _, st, _ = cv2.connectedComponentsWithStats(t)
    saida = np.zeros_like(m)
    for x, y, l, a, area in st[1:n]:
        if area / l >= 12:
            continue
        # os topos das letras de uma frase tambem formam um "traco", mas ele tem tinta logo acima ou abaixo
        acima, abaixo = m[max(0, y - 18):max(0, y - 5), x:x + l], m[y + a + 5:y + a + 18, x:x + l]
        if all(not lado.size or lado.any(axis=0).mean() < .4 for lado in (acima, abaixo)):
            saida[y:y + a, x:x + l] |= t[y:y + a, x:x + l]
    return saida


def reforcar(img):
    """Fecha as falhas das letras finas de um scan em preto e branco."""
    return cv2.GaussianBlur(cv2.erode(img, np.ones((2, 2), "uint8")), (0, 0), 1.4)


def sem_linhas(img):
    """Apaga as molduras das tabelas, que atrapalham a leitura."""
    m = tinta(img)
    linhas = linhas_horizontais(m) | linhas_verticais(m) | tracos_falhados(m, "h") | tracos_falhados(m, "v")
    linhas = cv2.dilate(linhas, np.ones((5, 5), "uint8"))
    saida = img.copy()
    saida[linhas > 0] = int(np.percentile(img, 80))
    return saida
