from datetime import date
import pytest
from gerador import nota, escanear
from notas import imagem, leitura
from notas.assinatura import ASSINADA, NAO_ASSINADA, DUVIDA


def ler(tmp_path, pdf):
    f = tmp_path / "x.pdf"; f.write_bytes(pdf)
    return [leitura.ler_pagina(i) for i in imagem.paginas(f)]


@pytest.mark.parametrize("tipo", "AB")
@pytest.mark.parametrize("scan", [dict(), dict(angulo=1.8, ruido=14), dict(angulo=-2.5), dict(invertida=True), dict(dpi=200), dict(risco=.5), dict(risco=.45, angulo=1.7)],
                         ids=["reta", "torta-ruido", "torta", "invertida", "200dpi", "risco", "risco-torta"])
@pytest.mark.parametrize("ass", [None, "normal", "grande"])
def test_campos(tmp_path, tipo, scan, ass):
    p, = ler(tmp_path, escanear(nota(tipo, assinatura=ass), **scan))
    assert (p.tipo, p.numero, p.cliente, p.doc, p.total, p.data) == (tipo, "0090004001", "JOSE DA SILVA TESTE", "11.222.333/0001-81", 27005, date(2026, 12, 19))
    assert p.confirmado >= {"numero", "total", "data", "cliente", "doc"}
    assert p.assinatura == (ASSINADA if ass else NAO_ASSINADA)
    assert p.giro == (180 if scan.get("invertida") else 0)
    assert (p.pagina, p.de) == (1, 1)


def test_rubrica_ou_fora_do_lugar_vira_duvida(tmp_path):
    for t in "AB":
        for a in ("rubrica", "abaixo"):
            assert ler(tmp_path, escanear(nota(t, assinatura=a)))[0].assinatura == DUVIDA, (t, a)


def test_assinatura_na_linha_do_rodape(tmp_path):
    for t in "AB":
        for scan in (dict(angulo=.9), dict(dpi=200, limiar=140, ruido=14, angulo=-.9)):
            assert ler(tmp_path, escanear(nota(t, assinatura="rodape"), **scan))[0].assinatura == ASSINADA, (t, scan)


@pytest.mark.parametrize("tipo", "AB")
@pytest.mark.parametrize("dpi,limiar", [(300, 140), (200, 165), (200, 140)])
def test_preto_e_branco_nunca_confirma_errado(tmp_path, tipo, dpi, limiar):
    p, = ler(tmp_path, escanear(nota(tipo), dpi=dpi, limiar=limiar, ruido=14, angulo=-.9))
    certo = dict(numero="0090004001", cliente="JOSE DA SILVA TESTE", doc="11.222.333/0001-81", total=27005, data=date(2026, 12, 19))
    assert {c for c in p.confirmado if getattr(p, c) != certo[c]} == set()
    assert p.assinatura != ASSINADA
    if dpi == 300:
        assert p.confirmado >= {"numero", "cliente", "doc", "total"}


def test_caneta_quase_apagada_nunca_vira_nao_assinada(tmp_path):
    """Duas falhas encontradas em teste aleatorio: caneta clara em preto e branco e rabisco colado na linha."""
    import cv2, numpy as np, pypdfium2, io
    from PIL import Image
    from notas import assinatura, ocr
    im = np.array(pypdfium2.PdfDocument(nota("A"))[0].render(scale=300/72, grayscale=True).to_pil())
    im = cv2.resize(im, (2480, round(im.shape[0] * 2480 / im.shape[1])))
    x0, x1, y = assinatura.achar_linha(imagem.tinta(im)); r = np.random.default_rng(1)
    clara, colada = im.copy(), im.copy()
    for _ in range(12):
        a, b = x0 + 60 + r.integers(0, 200), y - 25 - r.integers(0, 60); clara[b:b+3, a:a+3] = 0
    for k in range(8): cv2.ellipse(colada, (x0 + 300 + k * 26, y), (10, 9), 0, 180, 360, 60, 3)
    for img in (clara, colada):
        assert assinatura.verificar(img, ocr.palavras(imagem.sem_linhas(img))) == DUVIDA


def test_contatos(tmp_path):
    for t in "AB":
        p, = ler(tmp_path, escanear(nota(t, telefone="(16) 98765-4321")))
        assert p.telefone == "(16) 98765-4321" and leitura.parecido(p.email, "teste@exemplo.com") > .85 and p.endereco.startswith("RUA DE TESTE")


def test_observacao_impressa_nao_e_assinatura(tmp_path):
    obs = "ENTREGAR NA PARTE DA MANHA COM O SENHOR ANTONIO NO PORTAO DOS FUNDOS DA CASA AZUL"
    assert ler(tmp_path, escanear(nota("B", obs=obs)))[0].assinatura == NAO_ASSINADA
    assert ler(tmp_path, escanear(nota("B", obs=obs, assinatura="normal")))[0].assinatura == ASSINADA


def test_texto_impresso_sobre_a_linha_nunca_e_assinatura(tmp_path):
    for t in "AB":
        assert ler(tmp_path, escanear(nota(t, sobre_linha="OBRIGADO E VOLTE SEMPRE")))[0].assinatura == DUVIDA


def test_reimpressao_usa_data_da_venda(tmp_path):
    assert ler(tmp_path, escanear(nota("B", data="30/11/2026", impressa="19/12/2026")))[0].data == date(2026, 11, 30)


def test_desconto_e_milhar(tmp_path):
    p, = ler(tmp_path, escanear(nota("B", itens=[("1", "CAIXA DAGUA", "1,000", 1234567)], desconto=10000)))
    assert p.total == 1224567 and "total" in p.confirmado


def test_folha_estranha_e_branca(tmp_path):
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(tmp_path / "y.pdf"))
    for i in range(20): c.drawString(80, 700 - i * 20, "Lista de compras da semana: arroz e feijao")
    c.save()
    p = ler(tmp_path, escanear((tmp_path / "y.pdf").read_bytes(), branca=True))
    assert p[0].motivos and not p[0].numero and not p[0].branca
    assert p[1].branca


def test_documentos():
    v = leitura.doc_valido
    assert v("11.222.333/0001-81") and v("529.982.247-25") and v("12.ABC.345/01DE-35")
    assert not v("11.222.333/0001-82") and not v("529.982.247-24") and not v("111.111.111-11")
