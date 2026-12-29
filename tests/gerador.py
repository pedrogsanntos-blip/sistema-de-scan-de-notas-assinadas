"""Gera recibos ficticios nos dois modelos e simula o scan deles."""
import io, math, random
import cv2, numpy as np
import pypdfium2 as pdfium
from PIL import Image
from reportlab.pdfgen import canvas

W, H = 595, 842
ITENS = [("2019628031301", "JOELHO SOLDAVEL 25MM", "1,000", 6715), ("2039092720303", "FITA VEDA ROSCA 18X50", "2,000", 20290)]


def reais(c):
    return f"{c//100:,}".replace(",", ".") + f",{c%100:02d}"


def _rabisco(c, x, y, larg, alt, semente=1):
    r = random.Random(semente)
    p = c.beginPath(); n = 9
    p.moveTo(x, y)
    for i in range(n):
        x0 = x + larg * i / n; x1 = x + larg * (i + 1) / n
        p.curveTo(x0 + larg/n*.2, y + alt * r.uniform(.5, 1), x0 + larg/n*.8, y - alt * r.uniform(0, .35), x1, y + alt * r.uniform(0, .3))
    c.setLineWidth(1.1); c.setStrokeColorRGB(.1, .15, .5); c.drawPath(p); c.setStrokeColorRGB(0, 0, 0)


def nota(tipo="A", numero="0090004001", cliente="JOSE DA SILVA TESTE", doc="11.222.333/0001-81", itens=None,
         assinatura=None, obs="", data="19/12/2026", impressa=None, desconto=0, paginas=1, sobre_linha="",
         telefone="(16) 3000-2000", email="teste@exemplo.com", recado=""):
    """assinatura: None | 'normal' | 'rubrica' | 'grande' | 'abaixo'"""
    itens = ITENS if itens is None else itens
    soma = sum(i[3] for i in itens); total = soma - desconto
    buf = io.BytesIO(); c = canvas.Canvas(buf, pagesize=(W, H))
    f, b = ("Helvetica", "Helvetica-Bold") if tipo == "A" else ("Times-Roman", "Times-Bold")

    def t(x, y, s, bold=False, tam=7.5, dir=False, meio=False):
        c.setFont(b if bold else f, tam)
        (c.drawRightString if dir else c.drawCentredString if meio else c.drawString)(x, H - y, s)

    def linha(x0, y0, x1, y1, e=.8):
        c.setLineWidth(e); c.line(x0, H - y0, x1, H - y1)

    def caixa(x0, y0, x1, y1, r=0):
        c.setLineWidth(.8); c.roundRect(x0, H - y1, x1 - x0, y1 - y0, r)

    por = math.ceil(len(itens) / paginas)
    for pg in range(paginas):
        ultimo = pg == paginas - 1
        t(297, 31, "RECIBO DE VENDA", True, 11, meio=True)
        t(570, 30, f"{impressa or data} 07:16:08", tam=8 if tipo == "A" else 9, dir=True)
        t(130, 47, "LOJA FICTICIA DE MATERIAIS LTDA", True, 8.5)
        t(130, 59, "AVENIDA DE TESTE, 100"); t(130, 71, "CNPJ/CPF: 11.444.777/0001-61"); t(130, 83, "TEL: (16) 3000-1000")
        if tipo == "A":
            c.setDash(3, 2); caixa(480, 40, 572, 61); caixa(400, 92, 572, 111); c.setDash()
            t(492, 52, f"Nº   {numero}"); t(405, 103, "VENDEDOR: MARIA")
            t(28, 134, "CLIENTE", True, 8.5); caixa(24, 140, 573, 256, 6)
            linha(24, 167, 573, 167); linha(24, 194, 573, 194); linha(24, 220, 573, 220); linha(474, 140, 474, 218); linha(375, 194, 375, 218)
            t(28, 149, "NOME/RAZÃO SOCIAL", True); t(478, 149, "CNPJ/CPF", True); t(28, 159, cliente); t(478, 159, doc)
            t(28, 175, "EMAIL", True); t(478, 175, "TELEFONE", True); t(28, 185, email); t(478, 185, telefone)
            t(28, 201, "ENDEREÇO", True); t(380, 201, "BAIRRO/DISTRITO", True); t(478, 201, "CEP", True)
            t(28, 212, "RUA DE TESTE, 50"); t(380, 212, "CENTRO"); t(478, 212, "14000-000"); t(28, 230, "REFERÊNCIA ENDEREÇO", True)
            y = 282
        else:
            caixa(432, 53, 567, 108); t(435, 61, f"Nº {numero}"); t(435, 73, "Vendedor: MARIA")
            t(435, 84, f"Criação: {data} 07:16"); t(435, 95, f"Confirmação: {data} 07:16"); t(435, 106, f"Página {pg+1} de {paginas}")
            t(31, 149, "DESTINATÁRIO", True, 8.5); caixa(28, 151, 567, 247)
            linha(28, 188, 567, 188); linha(28, 223, 567, 223); linha(247, 151, 247, 188); linha(459, 151, 459, 188)
            t(31, 158, "NOME/RAZÃO SOCIAL", True); t(249, 158, "NOME FANTASIA", True); t(461, 158, "CNPJ/CPF", True)
            t(31, 169, cliente); t(461, 177, doc); t(31, 196, "EMAIL", True); t(502, 196, "TELEFONE", True); t(31, 214, email.upper()); t(502, 214, telefone)
            t(31, 231, "ENDEREÇO", True); t(380, 231, "BAIRRO/DISTRITO", True); t(502, 231, "CEP", True); t(31, 243, "RUA DE TESTE, 50"); t(380, 243, "CENTRO"); t(502, 243, "14000-000")
            y = 286
        t(28, y, "DADOS DO PRODUTO", True, 8.5); y += 12
        t(50, y, "CÓDIGO", True); t(170, y, "DESCRIÇÃO DOS PRODUTOS", True); t(385, y, "QTD", True); t(565, y, "SUBTOTAL", True, dir=True); y += 12
        for k in itens[pg*por:(pg+1)*por]:
            t(28, y, k[0]); t(115, y, k[1]); t(405, y, k[2], dir=True); t(565, y, reais(k[3]), dir=True); y += 10.5
        if ultimo:
            t(358, y+3, "TOTAIS DE MERCADORIAS" if tipo == "A" else "TOTAL DE MERCADORIAS", True, dir=True); t(565, y+3, reais(soma), True, dir=True); y += 24
            esq = 255 if tipo == "A" else 28
            meio = 522 if tipo == "A" else 492
            t(262 if tipo == "A" else 28, y, "TOTAIS", True, 8.5); y += 6
            linhas = ([("TOTAIS DE MERCADORIAS", soma), ("TOTAIS DE SERVIÇOS", 0), ("DESCONTO/ACRÉSCIMO NA VENDA", desconto)] if tipo == "A" else
                      [("TOTAL DE MERCADORIAS", soma), ("DESCONTO NA VENDA ($)", desconto), ("DESCONTO NA VENDA (%)", 0), ("ACRÉSCIMO NA VENDA ($)", 0), ("VALOR FRETE ($)", 0)])
            def bloco(y, linhas, com_total):
                topo = y; t(388, y+8, "DESCRIÇÃO", True, meio=True); t(545, y+8, "VALOR", True, meio=True); linha(esq, y+11, 572, y+11); y += 21
                for n, v in linhas:
                    t(meio-3, y, n, dir=True); t(568, y, reais(v), dir=True); y += 12
                if com_total:
                    linha(esq, y-7, 572, y-7); t(meio-3, y+2, "TOTAL", True, dir=True); t(568, y+2, reais(total), tipo == "B", dir=True); y += 12
                caixa(esq, topo, 572, y-4, 5 if tipo == "A" else 0); linha(meio, topo, meio, y-4); return y
            y = bloco(y, linhas, True) + 22
            t(28, y, "PAGAMENTO", True, 8.5); y += 14
            if tipo == "A":
                t(200, y, "FORMA DE PAGAMENTO", True, meio=True); t(412, y, "QTD DE PARCELAS", True, meio=True); t(520, y, "VALOR", True, meio=True); y += 18
                t(28, y, "CARTEIRA 30 DIAS"); t(460, y, "1", dir=True); t(568, y, reais(total), dir=True)
            else:
                t(297, y, "CARTEIRA 30 DIAS", True, meio=True); caixa(28, y+4, 567, y+36); linha(28, y+14, 567, y+14); linha(28, y+25, 567, y+25)
                t(80, y+12, "NÚMERO DA PARCELA", True, meio=True); t(485, y+12, "VALOR", True, meio=True); t(80, y+22, "1", meio=True); t(565, y+22, reais(total), dir=True)
                t(400, y+33, "TOTAL", True, dir=True); t(565, y+33, reais(total), True, dir=True); y += 30
            y += 24; t(262, y, "VALORES" if tipo == "A" else "TOTAIS", True, 8.5); y += 5
            y = bloco(y, [("TOTAIS DAS FORMAS DE PAGAMENTO" if tipo == "A" else "TOTAL DAS FORMAS DE PAGAMENTO", total), ("TROCO", 0)], False)
            if tipo == "B":
                t(31, y+16, "OBSERVAÇÕES", True, 8.5); linha(28, y+22, 567, y+22)
                if obs: t(31, y+32, obs)
                y += 55 + (8 if obs else 0)
            else:
                y += 62
            x0, x1 = (184, 414) if tipo == "A" else (176, 419)
            linha(x0, y, x1, y); t(299, y+10, cliente, meio=True, tam=7.5 if tipo == "A" else 9); t(299, y+24, doc, meio=True, tam=7.5 if tipo == "A" else 9)
            if sobre_linha: t(299, y-6, sobre_linha, True, meio=True)
            yy = H - y
            if assinatura == "normal": _rabisco(c, x0+30, yy+3, 150, 20)
            if assinatura == "grande": _rabisco(c, x0-10, yy-8, 240, 38, 3)
            if assinatura == "rubrica": _rabisco(c, x0+90, yy+3, 18, 12, 2)
            rod = max(768, y + 38) - 9; linha(28, rod, 567, rod)
            if assinatura == "rodape": _rabisco(c, x0-60, H-rod+1, 170, 24, 4)
            if recado: c.setFont("Helvetica-Oblique", 9); c.drawString(200, H - y - 38, recado)
            if assinatura == "abaixo": _rabisco(c, x0+30, yy-60, 150, 20)
        t(297, max(768, y + 38), "Obrigado e volte sempre!", True, meio=True)
        if tipo == "A": t(568, 816, f"Página {pg+1} de {paginas}", dir=True)
        c.showPage()
    c.save(); return buf.getvalue()


def escanear(pdf, angulo=0.0, ruido=6, dpi=300, invertida=False, risco=None, semente=0, branca=False, limiar=None):
    """PDF de impressao -> PDF so com imagem, como sai do scanner."""
    rng = np.random.default_rng(semente); saida = []
    for pag in pdfium.PdfDocument(pdf):
        im = np.array(pag.render(scale=dpi/72).to_pil().convert("RGB")); h, w = im.shape[:2]
        if angulo:
            im = cv2.warpAffine(im, cv2.getRotationMatrix2D((w/2, h/2), angulo, 1), (w, h), borderValue=(255, 255, 255))
        im = cv2.GaussianBlur(im, (3, 3), 0).astype(float) + rng.normal(0, ruido, im.shape[:2])[..., None]
        im = np.clip(im, 0, 255).astype("uint8")
        if risco: im[:, int(w*risco):int(w*risco)+3] = 60
        if invertida: im = im[::-1, ::-1]
        saida.append(Image.fromarray(im) if limiar is None else Image.fromarray(np.where(im[..., 0] < limiar, 0, 255).astype('uint8')).convert('1'))
        if branca: saida.append(Image.fromarray(np.clip(250 + rng.normal(0, 3, im.shape), 0, 255).astype("uint8")))
    b = io.BytesIO(); saida[0].save(b, "PDF", resolution=dpi, save_all=True, append_images=saida[1:]); return b.getvalue()


def juntar(*pdfs):
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter()
    for p in pdfs: w.append(PdfReader(io.BytesIO(p)))
    b = io.BytesIO(); w.write(b); return b.getvalue()
