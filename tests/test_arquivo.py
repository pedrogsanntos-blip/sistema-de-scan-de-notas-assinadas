import io, json
from datetime import date
import pytest
from openpyxl import load_workbook
from pypdf import PdfReader
from gerador import nota, escanear, juntar, ITENS
from notas import arquivo, leitura, planilha
from notas.arquivo import Arquivo, agrupar, nome_seguro
from notas.leitura import Pagina


def poe(a, nome, pdf):
    f = a.entrada / nome; f.write_bytes(pdf); return f


def nomes(a):
    return sorted(p.relative_to(a.raiz).as_posix() for p in a.raiz.rglob("*.pdf") if "Originais" not in p.parts)


def lida(numero="0090004001", cliente="JOSE DA SILVA TESTE", doc="11.222.333/0001-81", total=27005, data=date(2026, 12, 19), ass="ASSINADA", tipo="A", pagina=1, de=1, **k):
    return Pagina(tipo, numero, cliente, doc, total, data, pagina, de, ass, confirmado={"numero", "cliente", "doc", "total", "data"}, **k)


@pytest.fixture
def a(tmp_path):
    a = Arquivo(tmp_path / "Notas")
    for doc, nome in (("11.222.333/0001-81", "JOSE DA SILVA TESTE"), ("529.982.247-25", "MARIA & FILHOS LTDA")):
        a.reg.executa("INSERT INTO cadastro(chave,nome,pasta) VALUES(?,?,?)", doc, nome, nome)
    return a


@pytest.fixture
def vazio(tmp_path):
    return Arquivo(tmp_path / "Zero")


@pytest.fixture
def falso(monkeypatch):
    """Troca a leitura por respostas prontas, para testar so a organizacao."""
    fila = []
    monkeypatch.setattr(Arquivo, "_ler", lambda self, arq, total, avisar: [fila.pop(0) for _ in range(total)])
    return fila


def folhas(n):
    from pypdf import PdfWriter
    w = PdfWriter()
    for _ in range(n): w.add_blank_page(595, 842)
    b = io.BytesIO(); w.write(b); return b.getvalue()


def test_fluxo_completo_com_leitura_real(a):
    muitos = [(f"20196280313{i:02d}", f"ITEM DE TESTE {i}", "1,000", 1000) for i in range(20)]
    lote = juntar(escanear(nota("A", assinatura="normal"), branca=True),
                  escanear(nota("B", "0090004003", "MARIA & FILHOS LTDA", "529.982.247-25"), invertida=True),
                  escanear(nota("A", "0090004004", itens=muitos, paginas=2, assinatura="grande")),
                  escanear(nota("B", "0090004005", assinatura="rubrica")))
    r = a.processar(poe(a, "scan 1.pdf", lote))
    assert (r.folhas, r.notas, r.assinadas, r.nao_assinadas, r.conferir, r.brancas) == (6, 4, 2, 1, 1, 1)
    assert nomes(a) == ["2026-12/JOSE DA SILVA TESTE/0090004001_270,05_ASSINADA.pdf", "2026-12/JOSE DA SILVA TESTE/0090004004_200,00_ASSINADA.pdf",
                        "2026-12/MARIA & FILHOS LTDA/0090004003_270,05_NAO ASSINADA.pdf", "Conferir/0090004005_1-6.pdf"]
    pdf = PdfReader(a.raiz / "2026-12/MARIA & FILHOS LTDA/0090004003_270,05_NAO ASSINADA.pdf")
    assert "NÃO ASSINADA" in pdf.pages[0].extract_text() and pdf.pages[0].rotation == 0
    assert len(PdfReader(a.raiz / "2026-12/JOSE DA SILVA TESTE/0090004004_200,00_ASSINADA.pdf").pages) == 2
    assert not list(a.entrada.iterdir()) and len(list(a.originais.iterdir())) == 1
    # pessoa confere a duvida
    n, = a.pendentes()
    assert n["motivos"] == ["Assinatura em dúvida"] and n["numero"] == "0090004005"
    a.resolver(n["id"], n["numero"], n["cliente"], n["doc"], n["total"], date.fromisoformat(n["data"]), "ASSINADA")
    assert "2026-12/JOSE DA SILVA TESTE/0090004005_270,05_ASSINADA.pdf" in nomes(a) and not list(a.conferir.iterdir())
    wb = load_workbook(a.raiz / "2026-12/Resumo 2026-12.xlsx")
    linhas = list(wb["Notas"].iter_rows(min_row=2, values_only=True))
    assert [(l[0], l[4], l[6]) for l in linhas] == [("0090004001", 270.05, "ASSINADA"), ("0090004003", 270.05, "NÃO ASSINADA"), ("0090004004", 200, "ASSINADA"), ("0090004005", 270.05, "ASSINADA")]
    assert [l[:3] for l in wb["Verificar"].iter_rows(min_row=2, values_only=True)] == [("0090004002", "0090004002", 1)]


def test_imagem_jpg(a):
    from PIL import Image
    import pypdfium2 as p
    b = io.BytesIO(); p.PdfDocument(escanear(nota("A", assinatura="normal")))[0].render(scale=300/72).to_pil().save(b, "JPEG")
    assert a.processar(poe(a, "foto.JPG", b.getvalue())).assinadas == 1


def test_repetida_conta_uma_vez(a, falso):
    falso += [lida(ass="NAO ASSINADA"), lida(tipo="B"), lida(tipo="B")]
    r = a.processar(poe(a, "x.pdf", folhas(3)))
    assert r.repetidas == 2 and len(nomes(a)) == 3
    v, = planilha.vendas(a.reg, "2026-12")
    assert (v["assinatura"], v["copias"]) == ("ASSINADA", 3)


def test_mesmo_numero_com_outro_valor_vai_para_conferir(a, falso):
    falso += [lida(), lida(total=99)]
    r = a.processar(poe(a, "x.pdf", folhas(2)))
    assert (r.assinadas, r.conferir, r.repetidas) == (1, 1, 0)


@pytest.mark.parametrize("campo", ["numero", "cliente", "doc", "total", "data"])
def test_campo_sem_confirmacao_nunca_e_arquivado(a, falso, campo):
    # nome parecido com o cadastrado para o CNPJ ja e confirmacao; por isso aqui ele e bem diferente
    p = lida(cliente="NOME ILEGIVEL XYZ" if campo == "cliente" else "JOSE DA SILVA TESTE", doc="98.765.432/1098-70" if campo == "doc" else "11.222.333/0001-81"); p.confirmado.discard(campo); falso.append(p)
    assert a.processar(poe(a, "x.pdf", folhas(1))).conferir == 1


def sem_doc(numero, cliente, **k):
    p = lida(numero=numero, cliente=cliente, doc="", **k); p.confirmado.discard("doc"); return p


def test_so_falta_documento_nao_vai_para_conferir(vazio, falso):
    a = vazio
    falso += [sem_doc("0090004001", "CARLITOS - 21"), sem_doc("0090004002", "CARLITOS - 21"), sem_doc("0090004003", "CARLITOS - 22")]
    a.processar(poe(a, "x.pdf", folhas(3)))
    assert {tuple(n["motivos"]) for n in a.pendentes()} == {(arquivo.CLIENTE_NOVO,)}      # cliente novo: uma vez so
    resolve(a, a.pendentes()[0])
    assert [n["cliente"] for n in a.pendentes()] == ["CARLITOS - 22"]                    # o 22 e outro cliente
    falso.append(sem_doc("0090004004", "CARLITOS - 21"))
    assert a.processar(poe(a, "y.pdf", folhas(1))).assinadas == 1
    assert sum("/CARLITOS - 21/" in x for x in nomes(a)) == 3


def test_sem_documento_usa_o_cliente_com_mesmo_nome(a, falso):
    falso.append(sem_doc("0090004001", "JOSE DA SILVA TESTE"))
    assert a.processar(poe(a, "x.pdf", folhas(1))).assinadas == 1
    assert planilha.vendas(a.reg, "2026-12")[0]["doc"] == "11.222.333/0001-81"


def test_sem_documento_com_dois_homonimos_uma_pessoa_escolhe(a, falso):
    a.reg.executa("INSERT INTO cadastro(chave,nome,pasta) VALUES('111.444.777-35','JOSE DA SILVA TESTE','JOSE 2')")
    falso.append(sem_doc("0090004001", "JOSE DA SILVA TESTE"))
    assert a.processar(poe(a, "x.pdf", folhas(1))).conferir == 1


def test_mesclar(a, falso):
    falso += [lida(numero="0090004003", data=date(2026, 12, 20)), lida(numero="0090004001", ass="NAO ASSINADA"), lida(numero="0090004001"),
              lida(numero="0090004002", data=date(2026, 11, 5)), lida(numero="0090004009", doc="529.982.247-25", cliente="MARIA & FILHOS LTDA")]
    a.processar(poe(a, "x.pdf", folhas(5)))
    assert a.meses() == ["2026-12", "2026-11"]
    num = lambda *x: [v["numero"][-1] for v in a.buscar(*x)]
    assert num("josé silva", "2026-12") == ["1", "3"] and num("jose") == ["2", "1", "3"]
    assert num("11222333") == ["2", "1", "3"] and num("4009") == ["9"] and num("52998224725") == ["9"] and num("ninguem") == [] and len(num()) == 4
    v = a.buscar("jose", "2026-12"); assert v[0]["assinatura"] == "ASSINADA"      # copia assinada, uma vez
    antes = nomes(a)
    (a.raiz / v[1]["caminho"]).unlink()                                            # alguem apagou a nota da pasta
    p = a.mesclar(v[::-1])
    assert p.name == "JOSE DA SILVA TESTE_2026-12_2 notas.pdf" and len(PdfReader(p).pages) == 2
    assert [x for x in nomes(a) if "Mescladas" not in x] == antes
    assert a.mesclar(v).name.endswith("(2).pdf")
    assert a.mesclar(a.buscar()).name == "VARIOS CLIENTES_2026-11 a 2026-12_4 notas.pdf"
    with pytest.raises(ValueError): a.mesclar([])


def test_nova_versao_nao_desfaz_nao_assinada_ja_decidida(a, falso):
    a.reg.guarda_meta("leitura", 3); falso.append(lida(ass="NAO ASSINADA")); a.processar(poe(a, "x.pdf", folhas(1)))
    a._ler = lambda *x, **k: [lida()]
    assert a.revisar() is None and planilha.vendas(a.reg, "2026-12")[0]["assinatura"] == "NAO ASSINADA"


def test_duvida_e_paginas_faltando(a, falso):
    falso += [lida(ass="DUVIDA"), lida(numero="0090004002", pagina=1, de=2), lida(numero="0090004003", pagina=2, de=2), Pagina(motivos=["x"])]
    assert a.processar(poe(a, "x.pdf", folhas(4))).conferir == 4


def test_agrupar():
    pg = lambda n, x, y: Pagina(numero=n, pagina=x, de=y)
    assert agrupar([pg("1", 1, 2), pg("1", 2, 2), pg("2", 1, 1), Pagina(branca=True), pg("3", 1, 2), pg("4", 2, 2)]) == [[0, 1], [2], [4], [5]]


def resolve(a, n, **k):
    v = dict(numero=n["numero"], cliente=n["cliente"], doc=n["doc"], total=n["total"], data=date.fromisoformat(n["data"]), assinatura="ASSINADA")
    a.resolver(n["id"], **{**v, **k})


def test_nome_igual_documento_diferente(a, falso):
    falso += [lida(), lida(numero="0090004002", doc="111.444.777-35")]
    a.processar(poe(a, "x.pdf", folhas(2)))
    resolve(a, a.pendentes()[0])
    assert nomes(a)[0].startswith("2026-12/JOSE DA SILVA TESTE (11144477735)/")


def test_cliente_novo_e_conferido_uma_vez_so(vazio, falso):
    a = vazio
    falso += [lida(cliente="JOSE DA SILVA TESTF"), lida(numero="0090004002", ass="NAO ASSINADA"), lida(numero="0090004003", ass="DUVIDA"),
              lida(numero="0090004004", cliente="OUTRO NOME QUALQUER"), lida(numero="0090004005", doc="529.982.247-25", cliente="MARIA")]
    assert a.processar(poe(a, "x.pdf", folhas(5))).conferir == 5
    resolve(a, a.pendentes()[0], cliente="jose da silva teste")
    assert [n for n in nomes(a) if "Conferir" not in n] == ["2026-12/JOSE DA SILVA TESTE/0090004001_270,05_ASSINADA.pdf", "2026-12/JOSE DA SILVA TESTE/0090004002_270,05_NAO ASSINADA.pdf"]
    p = {n["numero"]: n for n in a.pendentes()}
    assert sorted(p) == ["0090004003", "0090004004", "0090004005"] and p["0090004003"]["motivos"] == ["Assinatura em dúvida"]
    resolve(a, p["0090004003"], cliente="JOSE SILVA")          # nome padrao prevalece
    assert {v["cliente"] for v in planilha.vendas(a.reg, "2026-12")} == {"JOSE DA SILVA TESTE"}
    falso.append(lida(numero="0090004006"))
    assert a.processar(poe(a, "y.pdf", folhas(1))).assinadas == 1


def test_liberar_nao_esconde_conflito_de_valor(vazio, falso):
    falso += [lida(), lida(total=99)]
    vazio.processar(poe(vazio, "x.pdf", folhas(2)))
    resolve(vazio, vazio.pendentes()[0])
    n, = vazio.pendentes()
    assert n["motivos"] == [arquivo.CONFLITO]


def test_nome_lido_com_erro_usa_o_cadastrado(a, falso):
    falso += [lida(), lida(numero="0090004002", cliente="J0SE DA SILVA TESTE")]
    a.processar(poe(a, "x.pdf", folhas(2)))
    assert all("/JOSE DA SILVA TESTE/" in n for n in nomes(a))


def test_retoma_apos_queda(a, falso, monkeypatch):
    ps = [lida(), lida(numero="0090004002"), lida(numero="0090004003")]
    falso += ps
    real, n = arquivo.montar, []
    def cai(*x):
        real(*x); n.append(1)
        if len(n) == 2: raise KeyboardInterrupt      # energia caiu depois de gravar o 2o arquivo
    monkeypatch.setattr(arquivo, "montar", cai)
    with pytest.raises(KeyboardInterrupt): a.processar(poe(a, "x.pdf", folhas(3)))
    monkeypatch.setattr(arquivo, "montar", real)
    falso[:] = ps
    b = Arquivo(a.raiz)
    assert b.retomar().assinadas == 3 and len(nomes(b)) == 3
    assert len(planilha.vendas(b.reg, "2026-12")) == 3 and b.retomar().notas == 0


def test_arquivo_ilegivel_e_guardado(a):
    r = a.processar(poe(a, "ruim.pdf", b"nao sou pdf"))
    assert r.erros and len(list(a.originais.iterdir())) == 1


def test_planilha_aberta_no_excel(a, falso, monkeypatch):
    falso.append(lida())
    real = planilha.os.replace
    def trava(o, d):
        if str(d).endswith(".xlsx"): raise PermissionError
        real(o, d)
    monkeypatch.setattr(planilha.os, "replace", trava)
    assert a.processar(poe(a, "x.pdf", folhas(1))).planilhas_abertas == ["2026-12"]
    monkeypatch.setattr(planilha.os, "replace", real)
    assert a.atualizar_planilhas() == [] and (a.raiz / "2026-12/Resumo 2026-12.xlsx").exists()


def test_espera_o_scanner_terminar(a, monkeypatch):
    t = [100.0]; monkeypatch.setattr(arquivo.time, "monotonic", lambda: t[0])
    f = poe(a, "x.pdf", folhas(1)[:50]); assert a.novos() == []
    t[0] += 10; assert a.novos() == []                       # incompleto
    f.write_bytes(folhas(1)); assert a.novos() == []
    t[0] += 5; assert a.novos() == [f]


def test_resolver_valida_e_descartar_preserva_original(a, falso):
    falso += [lida(ass="DUVIDA"), Pagina(motivos=["x"])]
    a.processar(poe(a, "x.pdf", folhas(2))); n, m = a.pendentes()
    for ruim in (dict(numero="abc"), dict(cliente=" "), dict(doc="11.222.333/0001-82"), dict(total=None), dict(data=None), dict(assinatura="DUVIDA")):
        with pytest.raises(ValueError):
            a.resolver(n["id"], **{**dict(numero="4001", cliente="A", doc="", total=1, data=date(2026, 12, 1), assinatura="ASSINADA"), **ruim})
    a.descartar(m["id"])
    assert len(a.pendentes()) == 1 and len(list(a.originais.iterdir())) == 1


def test_nome_seguro():
    assert nome_seguro('A/B: "C" LTDA.') == "A-B- -C- LTDA" and nome_seguro("CON") == "_CON"


def cad(**k):
    return {**dict(chave="11.222.333/0001-81", nome="JOSE DA SILVA TESTE", telefone="(16) 3000-2000", email="teste@exemplo.com", endereco="RUA DE TESTE, 50"), **k}


def nt(**k):
    return {**dict(cliente="JOSE DA SILVA TESTE", doc="", telefone="", email="", endereco=""), **k}


def test_semelhanca():
    from notas.semelhanca import procurar
    p = lambda n, ok, *cs: (lambda r: (r[0] and r[0]["chave"], [c["chave"] for c in r[1]]))(procurar(n, ok, cs))
    J = "11.222.333/0001-81"
    assert p(nt(cliente="J0SE DA SILVA TESTF", doc="11.222.838/0001-81"), False, cad())[0] == J            # CNPJ com 2 digitos mal lidos
    assert p(nt(telefone="(16) 3000-2000", email="TESTEOEXEMPLO.COM"), False, cad())[0] == J               # sem CNPJ, dois contatos
    assert p(nt(cliente="JOSE SILVA TESTE", doc=J, telefone="(16)3000-2000"), True, cad())[0] == J         # abreviado, mas CNPJ e telefone batem
    assert p(nt(), False, cad()) == (None, [J])                                                           # so o nome: sugere
    assert p(nt(doc="529.982.247-25", telefone="(16) 3000-2000"), True, cad()) == (None, [J])             # outro documento valido: nunca sozinho
    assert p(nt(doc="11.222.333/0001-8X"), False, cad(), cad(chave="11.222.333/0002-81"))[0] is None       # matriz ou filial?
    assert p(nt(cliente="PEDRO ALVARES"), False, cad()) == (None, [])


def test_mesmo_cliente_com_outro_cnpj_fica_na_mesma_pasta(a, falso):
    falso += [lida(), lida(numero="0090004002", doc="111.444.777-35", telefone="(16) 3000-2000")]
    a.processar(poe(a, "x.pdf", folhas(2)))
    n, = a.pendentes()
    c, iguais = a.sugestao(n)
    assert c["chave"] == "11.222.333/0001-81" and iguais == ["nome"]
    resolve(a, n, mesmo_que=c["chave"])
    assert all(x.startswith("2026-12/JOSE DA SILVA TESTE/") for x in nomes(a))
    falso.append(lida(numero="0090004003", doc="111.444.777-35"))
    assert a.processar(poe(a, "y.pdf", folhas(1))).assinadas == 1


def test_numero_zero_e_recusado(a, falso):
    falso.append(lida(ass="DUVIDA")); a.processar(poe(a, "x.pdf", folhas(1)))
    with pytest.raises(ValueError, match="zeros"): resolve(a, a.pendentes()[0], numero="00000")


def test_atualizacao_rele_duvidas_e_nao_assinadas(a, falso):
    falso += [lida(ass="NAO ASSINADA"), lida(numero="0090004002", ass="DUVIDA"), lida(numero="0090004003", ass="NAO ASSINADA"), lida(numero="0090004004")]
    a.processar(poe(a, "x.pdf", folhas(4)))
    lidas = {0: lida(), 1: lida(numero="0090004002"), 2: lida(numero="0090004003", ass="NAO ASSINADA")}
    a._ler = lambda arq, total, avisar, so=None: [lidas[i] for i in so]
    assert a.revisar() == (1, 1)
    assert nomes(a) == ["2026-12/JOSE DA SILVA TESTE/0090004002_270,05_ASSINADA.pdf", "2026-12/JOSE DA SILVA TESTE/0090004003_270,05_NAO ASSINADA.pdf",
                        "2026-12/JOSE DA SILVA TESTE/0090004004_270,05_ASSINADA.pdf", "Conferir/0090004001_1-1.pdf"]
    assert a.pendentes()[0]["motivos"] == [arquivo.PASSOU] and a.revisar() is None


def test_base_da_versao_2_e_aproveitada(tmp_path):
    import sqlite3
    r = tmp_path / "N"; r.mkdir(); c = sqlite3.connect(r / "registro.db")
    c.executescript("""CREATE TABLE lotes(id INTEGER PRIMARY KEY, origem TEXT, arquivo TEXT, quando TEXT, estado TEXT DEFAULT 'pendente');
    CREATE TABLE notas(id INTEGER PRIMARY KEY, lote INTEGER, folhas TEXT, giros TEXT, numero TEXT, data TEXT, cliente TEXT, doc TEXT, total INTEGER, tipo TEXT, assinatura TEXT, estado TEXT, motivos TEXT, caminho TEXT, UNIQUE(lote, folhas));
    CREATE TABLE clientes(chave TEXT PRIMARY KEY, nome TEXT, pasta TEXT UNIQUE); INSERT INTO clientes VALUES('11.222.333/0001-81','JOSE DA SILVA TESTE','JOSE');
    INSERT INTO notas VALUES(1,1,'[0]','[0]','1','2026-12-01','X','',1,'A','DUVIDA','conferir','["x"]','Conferir/x.pdf');"""); c.close()
    for _ in range(2):
        a = Arquivo(r)
        assert a.nome_cadastrado("11.222.333/0001-81") == "JOSE DA SILVA TESTE" and a.sugestao(a.pendentes()[0]) is None


def test_paginacao_ilegivel_na_continuacao():
    p = [Pagina(numero="1", pagina=1, de=2), Pagina(numero="1", pagina=1, de=1, pagina_deduzida=True)]
    assert agrupar(p) == [[0, 1]] and p[1].pagina == 2


def test_scan_preto_e_branco_e_avisado(tmp_path):
    f = tmp_path / "a.pdf"
    for limiar, r in ((140, True), (None, False)):
        f.write_bytes(escanear(nota("A"), dpi=100, limiar=limiar)); assert arquivo.sem_tons_de_cinza(f) is r
