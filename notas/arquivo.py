"""Organiza os scans: separa as notas, poe o selo e guarda na pasta certa."""
import io
import json
import logging
import os
import re
import shutil
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, fields
from datetime import date, datetime
from pathlib import Path

from PIL import Image, ImageSequence
from pypdf import PdfReader, PdfWriter, Transformation
from reportlab.pdfgen import canvas

from . import imagem, leitura, ocr, planilha, semelhanca
from .assinatura import ASSINADA, DUVIDA, NAO_ASSINADA
from .registro import Registro

log = logging.getLogger("notas")
EXTENSOES = imagem.IMAGENS | {".pdf"}
CLIENTE_NOVO = "Cliente novo: confira o nome e o CNPJ/CPF"
CONFLITO = "Já existe nota com este número e outro cliente ou valor"
PASSOU = "Pode ter assinatura fora do lugar que a versão anterior não viu"
VERSAO_LEITURA = 4      # aumentar quando a leitura melhorar: as notas em duvida sao relidas
FAIXA = 30      # altura do selo, em pontos


@dataclass
class Resumo:
    folhas: int = 0
    notas: int = 0
    assinadas: int = 0
    nao_assinadas: int = 0
    conferir: int = 0
    repetidas: int = 0
    brancas: int = 0
    preto_branco: int = 0
    erros: list = field(default_factory=list)
    planilhas_abertas: list = field(default_factory=list)

    def soma(self, outro):
        for f in fields(self):
            setattr(self, f.name, getattr(self, f.name) + getattr(outro, f.name))
        return self


def reais(c):
    return ("-" if c < 0 else "") + f"{abs(c) // 100},{abs(c) % 100:02d}"


def nome_seguro(s, limite=80):
    """Nome aceito pelo Windows."""
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", " ".join(s.split()))[:limite].strip(" .")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", s.split(".")[0]):
        s = "_" + s
    return s or "SEM NOME"


def agrupar(pags):
    """Junta as folhas da mesma nota ('Pagina 1 de 2', 'Pagina 2 de 2')."""
    grupos = []
    for i, p in enumerate(pags):
        if p.branca:
            continue
        ant = pags[grupos[-1][-1]] if grupos else None
        if ant and p.pagina_deduzida and ant.pagina and ant.pagina < ant.de and p.numero and p.numero == ant.numero:
            p.pagina, p.de = ant.pagina + 1, ant.de      # numeracao ilegivel, mas e a continuacao
        if (ant and p.pagina and p.pagina > 1 and ant.pagina == p.pagina - 1 and ant.de == p.de
                and (not p.numero or not ant.numero or p.numero == ant.numero)):
            grupos[-1].append(i)
        else:
            grupos.append([i])
    return grupos


def montar(origem, folhas, giros, assinatura, destino):
    """Cria o PDF da nota a partir do scan original. O selo fica numa faixa extra: nao cobre nada."""
    if origem.suffix.lower() in imagem.IMAGENS:
        b = io.BytesIO()
        with Image.open(origem) as im:
            quadros = [q.convert("RGB") for q in ImageSequence.Iterator(im)]
            # largura A4 qualquer que seja a resolucao gravada na foto
            quadros[0].save(b, "PDF", resolution=min(quadros[0].size) / 8.27, save_all=True, append_images=quadros[1:])
        leitor = PdfReader(b)
    else:
        leitor = PdfReader(str(origem))
    w = PdfWriter()
    for folha, giro in zip(folhas, giros):
        pag = PdfWriter().add_page(leitor.pages[folha])
        if giro:
            pag.rotate(giro)
        if pag.rotation:
            pag.transfer_rotation_to_content()
        l, a = float(pag.mediabox.width), float(pag.mediabox.height)
        nova = w.add_blank_page(l, a + (FAIXA if assinatura else 0))
        nova.merge_transformed_page(pag, Transformation().translate(-float(pag.mediabox.left), -float(pag.mediabox.bottom)))
        if assinatura:
            nova.merge_page(_selo(l, a + FAIXA, assinatura))
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_name(destino.name + ".tmp")
    with open(tmp, "wb") as f:
        w.write(f)
    os.replace(tmp, destino)


def _selo(l, a, assinatura):
    b = io.BytesIO()
    c = canvas.Canvas(b, pagesize=(l, a))
    ok = assinatura == ASSINADA
    c.setFillColorRGB(*((.05, .5, .2) if ok else (.78, .1, .1)))
    c.rect(0, a - FAIXA, l, FAIXA, stroke=0, fill=1)
    c.setFillColorRGB(1, 1, 1)
    c.setFont("Helvetica-Bold", 17)
    c.drawCentredString(l / 2, a - FAIXA + 9, "ASSINADA" if ok else "NÃO ASSINADA")
    c.save()
    b.seek(0)
    return PdfReader(b).pages[0]


def sem_tons_de_cinza(arq):
    """O scanner gravou em preto e branco puro (1 bit)? E a pior qualidade para ler."""
    try:
        if arq.suffix.lower() in imagem.IMAGENS:
            with Image.open(arq) as im:
                return im.mode == "1"
        xs = PdfReader(str(arq)).pages[0]["/Resources"].get_object().get("/XObject", {}).get_object()
        return any(x.get_object().get("/BitsPerComponent") == 1 for x in xs.values())
    except Exception:
        return False


class Arquivo:
    def __init__(self, raiz):
        self.raiz = Path(raiz)
        self.entrada, self.originais, self.conferir = (self.raiz / n for n in ("Entrada", "Originais", "Conferir"))
        for p in (self.entrada, self.originais, self.conferir):
            p.mkdir(parents=True, exist_ok=True)
        self.reg = Registro(self.raiz / "registro.db")
        self._trava = threading.RLock()
        self._vistos = {}

    # ---------- entrada ----------
    def novos(self):
        """Arquivos que ja terminaram de chegar do scanner (tamanho parado por alguns segundos)."""
        prontos, atuais = [], {}
        for f in sorted(self.entrada.iterdir()):
            try:
                if not f.is_file() or f.suffix.lower() not in EXTENSOES or f.name.startswith("~"):
                    continue
                st = f.stat()
                marca = (st.st_size, st.st_mtime)
                antes, desde = self._vistos.get(f, (None, 0))
                desde = desde if antes == marca else time.monotonic()
                atuais[f] = (marca, desde)
                if not st.st_size or time.monotonic() - desde < 4:
                    continue
                with open(f, "rb+"):      # falha se o scanner ainda estiver gravando
                    pass
                try:
                    imagem.quantas(f)
                except Exception:
                    if time.monotonic() - desde < 60:
                        continue
                prontos.append(f)
            except OSError:
                continue
        self._vistos = atuais
        return prontos

    def processar(self, caminho, avisar=lambda feito, total: None):
        caminho = Path(caminho)
        agora = datetime.now()
        base = f"{agora:%Y-%m-%d_%H%M%S}_{nome_seguro(caminho.stem, 60)}"
        nome, n = base + caminho.suffix.lower(), 1
        with self._trava:
            while (self.originais / nome).exists() or self.reg.consulta("SELECT 1 FROM lotes WHERE arquivo=?", nome):
                n += 1
                nome = f"{base}_{n}{caminho.suffix.lower()}"
            lote = self.reg.executa("INSERT INTO lotes(origem, arquivo, quando) VALUES(?,?,?)", str(caminho), nome, agora.isoformat(timespec="seconds"))
        return self._lote(lote, avisar)

    def retomar(self, avisar=lambda feito, total: None):
        """Termina lotes interrompidos (queda de energia, PC desligado)."""
        r = Resumo()
        for l in self.reg.consulta("SELECT id FROM lotes WHERE estado='pendente' ORDER BY id"):
            r.soma(self._lote(l["id"], avisar))
        return r

    def _lote(self, id_, avisar):
        l, = self.reg.consulta("SELECT * FROM lotes WHERE id=?", id_)
        arq, origem = self.originais / l["arquivo"], Path(l["origem"])
        if not arq.exists():
            if not origem.exists():
                self.reg.executa("UPDATE lotes SET estado='erro' WHERE id=?", id_)
                return Resumo(erros=[f"O arquivo {origem.name} sumiu antes de ser guardado"])
            shutil.move(str(origem), str(arq))
        r = Resumo()
        try:
            total = imagem.quantas(arq)
            if not total:
                raise ValueError("sem folhas")
        except Exception:
            log.exception("arquivo ilegivel %s", arq)
            self.reg.executa("UPDATE lotes SET estado='erro' WHERE id=?", id_)
            r.erros.append(f"Não consegui abrir {origem.name}. Ele está guardado em Originais: escaneie de novo.")
            return r
        pags = self._ler(arq, total, avisar)
        r.folhas, r.brancas = total, sum(p.branca for p in pags)
        r.preto_branco = int(sem_tons_de_cinza(arq))
        meses = set()
        with self._trava:
            for g in agrupar(pags):
                self._guardar(id_, arq, g, [pags[i] for i in g], r, meses)
            self.reg.executa("UPDATE lotes SET estado='pronto' WHERE id=?", id_)
            r.planilhas_abertas = self.atualizar_planilhas(meses)
        return r

    def _ler(self, arq, total, avisar, so=None):
        """Le varias folhas ao mesmo tempo, sem carregar a pilha inteira na memoria."""
        n = max(1, min(4, (os.cpu_count() or 2) - 1))
        saida, fila = [], deque()

        def um(img):
            try:
                return leitura.ler_pagina(img)
            except ocr.LeitorAusente:
                raise
            except Exception:
                log.exception("erro lendo folha de %s", arq)
                return leitura.Pagina(motivos=["Erro ao ler a folha"])

        def recolher():
            saida.append(fila.popleft().result())
            avisar(len(saida), total)
        with ThreadPoolExecutor(n) as pool:
            for img in imagem.paginas(arq, so):
                fila.append(pool.submit(um, img))
                if len(fila) > n:
                    recolher()
            while fila:
                recolher()
        return saida

    # ---------- destino de cada nota ----------
    def _guardar(self, lote, arq, folhas, pags, r, meses):
        r.notas += 1
        v = self._juntar(pags)
        existente = self.reg.consulta("SELECT * FROM notas WHERE lote=? AND folhas=?", lote, json.dumps(folhas))
        if existente:       # ja guardada antes de uma interrupcao
            e = existente[0]
            self._contar(r, e)
            if e["data"]:
                meses.add(e["data"][:7])
            return
        irmas = self._irmas(v)
        if self._conflito(v, irmas):
            v["motivos"].append(CONFLITO)
        r.repetidas += bool(irmas) and not v["motivos"]
        v |= dict(lote=lote, folhas=json.dumps(folhas), giros=json.dumps([p.giro for p in pags]))
        if v["motivos"]:
            destino = self.conferir / f"{v['numero'] or 'SEM NUMERO'}_{lote}-{folhas[0] + 1}.pdf"
            montar(arq, folhas, [p.giro for p in pags], None, destino)
            v["estado"] = "conferir"
        else:
            destino = self._destino(v)
            montar(arq, folhas, [p.giro for p in pags], v["assinatura"], destino)
            v["estado"] = "arquivada"
            meses.add(v["data"][:7])
            self._aprender_contatos(v)
        self.reg.nova_nota(**{**v, "motivos": json.dumps(v["motivos"], ensure_ascii=False), "caminho": destino.relative_to(self.raiz).as_posix()})
        self._contar(r, v)

    def _irmas(self, v):
        return self.reg.consulta("SELECT * FROM notas WHERE numero=? AND numero<>'' AND estado='arquivada'", v["numero"])

    @staticmethod
    def _conflito(v, irmas):
        return any((i["doc"], i["total"]) != (v["doc"], v["total"]) for i in irmas)

    @staticmethod
    def _contar(r, v):
        if v["estado"] == "conferir":
            r.conferir += 1
        elif v["estado"] == "arquivada":
            if v["assinatura"] == ASSINADA:
                r.assinadas += 1
            else:
                r.nao_assinadas += 1

    def _juntar(self, pags):
        """Une as folhas da nota e lista o que precisa de conferencia."""
        def primeiro(campo, ps=pags):
            return next(((getattr(p, campo), campo in p.confirmado) for p in ps if getattr(p, campo) not in ("", None)), ("", False))
        motivos = [m for p in pags for m in p.motivos]
        (numero, n_ok), (cliente, c_ok), (doc, d_ok), (data, dt_ok) = (primeiro(c) for c in ("numero", "cliente", "doc", "data"))
        total, t_ok = primeiro("total", pags[::-1])
        tipo, _ = primeiro("tipo")
        contatos = {c: primeiro(c)[0] for c in ("telefone", "email", "endereco")}
        novo = False
        if cliente:
            lida = dict(cliente=cliente, doc=doc, **contatos)
            igual, _ = semelhanca.procurar(lida, d_ok, self.reg.consulta("SELECT * FROM cadastro"))
            if igual:      # nome, CNPJ e contatos apontam para um cliente ja conferido
                cliente, c_ok = igual["nome"], True
                doc, d_ok = igual["chave"], True
            elif doc and d_ok:
                if self.nome_cadastrado(doc):
                    c_ok = False
                else:
                    novo = True
            elif not doc and c_ok:      # so falta o CNPJ/CPF: o nome basta
                cadastro = self.reg.consulta("SELECT * FROM cadastro")
                igual = semelhanca.so_pelo_nome(cliente, cadastro)
                if igual:
                    cliente, d_ok = igual["nome"], True
                    doc = "" if igual["chave"].startswith("NOME:") else igual["chave"]
                elif not any(semelhanca.nomes_iguais(cliente, c["nome"]) for c in cadastro):
                    novo = d_ok = True
        if not motivos:
            for ok, nome in ((n_ok, "Número"), (c_ok, "Cliente"), (d_ok, "CNPJ/CPF"), (t_ok, "Total"), (dt_ok, "Data"), (bool(tipo), "Tipo da nota")):
                if not ok:
                    motivos.append(f"{nome} não confirmado")
            fim = pags[-1]
            if pags[0].pagina is None:
                motivos.append("Quantidade de páginas não lida")
            elif pags[0].pagina != 1 or fim.pagina != fim.de:
                motivos.append("Faltam páginas desta nota")
            if pags[-1].assinatura not in (ASSINADA, NAO_ASSINADA):
                motivos.append("Assinatura em dúvida")
            if novo:      # o primeiro nome vira o padrao: so uma pessoa pode cadastrar
                motivos.append(CLIENTE_NOVO)
        return dict(numero=numero, cliente=cliente, doc=doc, total=total if total != "" else None, data=data.isoformat() if data else "",
                    tipo=tipo, assinatura=pags[-1].assinatura or DUVIDA, motivos=motivos, **contatos)

    def _aprender_contatos(self, v):
        """Guarda telefone, email e endereco do cliente na primeira vez que aparecem."""
        for c in ("telefone", "email", "endereco"):
            if v["doc"] and v.get(c):
                self.reg.executa(f"UPDATE cadastro SET {c}=? WHERE chave=? AND {c}=''", v[c], v["doc"])

    def sugestao(self, n):
        """Cliente ja cadastrado que se parece com o desta nota: (cadastro, o que coincide) ou None."""
        doc = n["doc"] or ""
        igual, parecidos = semelhanca.procurar(n, bool(doc) and leitura.doc_valido(doc), self.reg.consulta("SELECT * FROM cadastro"))
        achado = igual or (parecidos[0] if parecidos else None)
        return (achado, semelhanca.coincide(n, achado)) if achado and achado["chave"] != doc else None

    # ---------- melhoria da leitura ----------
    def revisar(self, avisar=lambda feito, total: None):
        """Depois de uma atualizacao: rele as notas em duvida e as marcadas como nao assinadas.
        Devolve (guardadas, voltaram) ou None se nao havia o que fazer."""
        feita = self.reg.meta("leitura", 0)
        if feita == VERSAO_LEITURA:
            return None
        # as nao assinadas so sao revistas uma vez: depois disso a decisao da pessoa vale
        ns = self.reg.consulta("SELECT * FROM notas WHERE estado='conferir' OR (estado='arquivada' AND assinatura=? AND ?<3) ORDER BY id", NAO_ASSINADA, feita)
        guardadas, voltaram, meses = 0, 0, set()
        for i, antiga in enumerate(ns):
            arq, folhas, _ = self._origem(antiga)
            if not arq.exists():
                continue
            pags = self._ler(arq, len(folhas), lambda *_: None, folhas)
            avisar(i + 1, len(ns))
            with self._trava:
                n, = self.reg.consulta("SELECT * FROM notas WHERE id=?", antiga["id"])
                if n != antiga:      # alguem mexeu nela enquanto era relida
                    continue
                if n["estado"] == "arquivada":
                    if pags[-1].assinatura != NAO_ASSINADA:
                        self._devolver(n, pags[-1].assinatura)
                        voltaram += 1
                        meses.add(n["data"][:7])
                    continue
                v = self._juntar(pags)
                if self._conflito(v, self._irmas(v)):
                    v["motivos"].append(CONFLITO)
                giros = json.dumps([p.giro for p in pags])
                if len(v["motivos"]) > len(json.loads(n["motivos"])):
                    continue
                if v["motivos"]:
                    self.reg.altera_nota(n["id"], **{**v, "giros": giros, "motivos": json.dumps(v["motivos"], ensure_ascii=False)})
                else:
                    self._arquivar({**n, "giros": giros}, {**v, "giros": giros})
                    guardadas += 1
                    meses.add(v["data"][:7])
        with self._trava:
            self.reg.guarda_meta("leitura", VERSAO_LEITURA)
            self.atualizar_planilhas(meses)
        return (guardadas, voltaram) if guardadas or voltaram else None

    def _arquivar(self, n, v):
        destino = self._destino(v)
        montar(*self._origem(n), v["assinatura"], destino)
        self.reg.altera_nota(n["id"], **{**v, "estado": "arquivada", "motivos": "[]", "caminho": destino.relative_to(self.raiz).as_posix()})
        self._limpar_copia(n)
        self._aprender_contatos(v)

    def _devolver(self, n, assinatura):
        """Tira da pasta do cliente uma nota que precisa ser vista de novo."""
        destino = self.conferir / f"{n['numero']}_{n['lote']}-{json.loads(n['folhas'])[0] + 1}.pdf"
        montar(*self._origem(n), None, destino)
        self.reg.altera_nota(n["id"], estado="conferir", assinatura=assinatura, motivos=json.dumps([PASSOU], ensure_ascii=False),
                             caminho=destino.relative_to(self.raiz).as_posix())
        self._limpar_copia(n)

    def _pasta_cliente(self, nome, doc):
        chave = doc or "NOME:" + leitura.simples(nome)
        r = self.reg.consulta("SELECT pasta FROM cadastro WHERE chave=?", chave)
        if r:
            return r[0]["pasta"]
        pasta = nome_seguro(nome)
        if self.reg.consulta("SELECT 1 FROM cadastro WHERE upper(pasta)=upper(?)", pasta):
            pasta = f"{pasta} ({re.sub(r'[^0-9A-Z]', '', doc) or 'sem documento'})"
        self.reg.executa("INSERT INTO cadastro(chave, nome, pasta) VALUES(?,?,?)", chave, nome, pasta)
        return pasta

    def _destino(self, v):
        pasta = self.raiz / v["data"][:7] / self._pasta_cliente(v["cliente"], v["doc"])
        base, n = f"{nome_seguro(v['numero'])}_{reais(v['total'])}_{v['assinatura']}", 1
        nome = base + ".pdf"
        # so e "ocupado" se estiver no registro; sobra de interrupcao e regravada
        while self.reg.consulta("SELECT 1 FROM notas WHERE caminho=?", (pasta / nome).relative_to(self.raiz).as_posix()):
            n += 1
            nome = f"{base} ({n}).pdf"
        return pasta / nome

    # ---------- conferencia ----------
    def pendentes(self):
        ns = self.reg.consulta("SELECT * FROM notas WHERE estado='conferir' ORDER BY id")
        for n in ns:
            n["motivos"] = json.loads(n["motivos"])
        return ns

    def nome_cadastrado(self, doc):
        """Nome padrao do cliente com este CNPJ/CPF, ou None se ainda nao foi conferido."""
        d = re.sub(r"[^0-9A-Z]", "", doc.upper())
        for c in self.reg.consulta("SELECT chave, nome FROM cadastro WHERE chave NOT LIKE 'NOME:%'"):
            if d and re.sub(r"[^0-9A-Z]", "", c["chave"]) == d:
                return c["nome"]
        return None

    def _liberar(self, doc, nome):
        """Cliente conferido uma vez: as outras notas dele nao precisam repetir a conferencia."""
        meses = set()
        for n in self.pendentes():
            if n["doc"] != doc or CLIENTE_NOVO not in n["motivos"] or not semelhanca.nomes_iguais(nome, n["cliente"], .85 if doc else .93):
                continue
            motivos = [m for m in n["motivos"] if m not in (CLIENTE_NOVO, "Cliente não confirmado", CONFLITO)]
            v = {**n, "cliente": nome}
            if self._conflito(v, self._irmas(v)):
                motivos.append(CONFLITO)
            if motivos:
                self.reg.altera_nota(n["id"], cliente=nome, motivos=json.dumps(motivos, ensure_ascii=False))
                continue
            destino = self._destino(v)
            montar(*self._origem(n), n["assinatura"], destino)
            self.reg.altera_nota(n["id"], cliente=nome, estado="arquivada", motivos="[]", caminho=destino.relative_to(self.raiz).as_posix())
            self._limpar_copia(n)
            meses.add(n["data"][:7])
        return meses

    def _origem(self, n):
        l, = self.reg.consulta("SELECT arquivo FROM lotes WHERE id=?", n["lote"])
        return self.originais / l["arquivo"], json.loads(n["folhas"]), json.loads(n["giros"])

    def resolver(self, id_, numero, cliente, doc, total, data, assinatura, mesmo_que=None):
        """Guarda a nota com os dados conferidos por uma pessoa. Devolve as planilhas que estavam abertas."""
        numero, cliente, doc = numero.strip(), " ".join(cliente.split()).upper(), doc.strip().upper()
        if not re.fullmatch(r"\d{1,15}", numero):
            raise ValueError("Informe o número da nota, só com dígitos.")
        if not int(numero):
            raise ValueError("O número da nota não pode ser só zeros. Ele fica no alto da folha, à direita.")
        numero = numero.zfill(10)
        if not cliente:
            raise ValueError("Informe o nome do cliente.")
        if doc:
            d = re.sub(r"[^0-9A-Z]", "", doc)
            if not leitura.doc_valido(d):
                raise ValueError("CNPJ/CPF inválido. Confira os dígitos ou deixe em branco.")
            doc = f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}" if len(d) == 11 else f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"
        if not isinstance(total, int):
            raise ValueError("Informe o valor total, por exemplo 270,05.")
        if not isinstance(data, date):
            raise ValueError("Informe a data da venda, por exemplo 19/12/2026.")
        if assinatura not in (ASSINADA, NAO_ASSINADA):
            raise ValueError("Escolha se a nota está assinada ou não.")
        with self._trava:
            n, = self.reg.consulta("SELECT * FROM notas WHERE id=? AND estado='conferir'", id_)
            if mesmo_que and doc and not self.nome_cadastrado(doc):      # outro CNPJ/CPF do mesmo cliente: mesma pasta
                self.reg.executa("INSERT INTO cadastro(chave, nome, pasta) SELECT ?, nome, pasta FROM cadastro WHERE chave=?", doc, mesmo_que)
            cliente = self.nome_cadastrado(doc) or cliente      # um CNPJ/CPF, um nome so
            v = dict(numero=numero, cliente=cliente, doc=doc, total=total, data=data.isoformat(), assinatura=assinatura)
            destino = self._destino(v)
            montar(*self._origem(n), assinatura, destino)
            self.reg.altera_nota(id_, **v, estado="arquivada", motivos="[]", caminho=destino.relative_to(self.raiz).as_posix())
            self._limpar_copia(n)
            self._aprender_contatos({**n, **v})
            meses = self._liberar(doc, cliente)
            return self.atualizar_planilhas(meses | {v["data"][:7]})

    def descartar(self, id_):
        """Folha que nao e nota: sai da conferencia, mas continua em Originais."""
        with self._trava:
            n, = self.reg.consulta("SELECT * FROM notas WHERE id=? AND estado='conferir'", id_)
            self.reg.altera_nota(id_, estado="descartada", caminho="")
            self._limpar_copia(n)

    def _limpar_copia(self, n):
        # apaga so a copia feita pelo programa; o scan original permanece em Originais
        try:
            (self.raiz / n["caminho"]).unlink(missing_ok=True)
        except OSError:
            log.warning("copia em uso: %s", n["caminho"])

    # ---------- mesclar ----------
    def meses(self):
        """Meses com notas guardadas, do mais novo para o mais antigo."""
        return [r["m"] for r in self.reg.consulta("SELECT DISTINCT substr(data,1,7) m FROM notas WHERE estado='arquivada' ORDER BY m DESC")]

    def buscar(self, texto="", mes=None):
        """Vendas guardadas (uma por numero, com a copia assinada se houver) por nome, CNPJ/CPF ou numero."""
        palavras = leitura.simples(texto).split()
        so = lambda s: re.sub(r"[^0-9A-Z]", "", s)
        achadas = []
        for v in planilha.vendas(self.reg, mes or ""):
            nome = leitura.simples(v["cliente"])
            codigos = (so(v["doc"].upper()), v["numero"])
            if all(p in nome or (so(p) and any(ch.isdigit() for ch in p) and any(so(p) in c for c in codigos)) for p in palavras):
                achadas.append(v)
        return sorted(achadas, key=lambda v: (leitura.simples(v["cliente"]), v["data"], v["numero"]))

    def mesclar(self, notas):
        """Junta os PDFs das notas, por data, em um arquivo novo. As notas originais nao mudam."""
        if not notas:
            raise ValueError("Marque pelo menos uma nota.")
        notas = sorted(notas, key=lambda v: (v["data"], v["numero"]))
        w = PdfWriter()
        pasta = self.raiz / "Mescladas"
        pasta.mkdir(exist_ok=True)
        for v in notas:
            pdf = self.raiz / v["caminho"]
            if not pdf.exists():      # movida ou renomeada a mao: refaz a partir do scan original
                montar(*self._origem(v), v["assinatura"], pdf)
            w.append(str(pdf), import_outline=False)
        nomes, meses = {v["cliente"] for v in notas}, sorted({v["data"][:7] for v in notas})
        nome = nome_seguro(nomes.pop() if len(nomes) == 1 else "VARIOS CLIENTES")
        periodo = meses[0] if len(meses) == 1 else f"{meses[0]} a {meses[-1]}"
        base, n = f"{nome}_{periodo}_{len(notas)} nota{'s' if len(notas) > 1 else ''}", 1
        destino = pasta / f"{base}.pdf"
        while destino.exists():
            n += 1
            destino = pasta / f"{base} ({n}).pdf"
        tmp = destino.with_name(destino.name + ".tmp")
        with open(tmp, "wb") as f:
            w.write(f)
        os.replace(tmp, destino)
        return destino

    # ---------- planilhas ----------
    def atualizar_planilhas(self, meses=()):
        """Regrava as planilhas; as que estiverem abertas no Excel ficam para depois."""
        with self._trava:
            fila = set(self.reg.meta("planilhas", [])) | set(meses)
            self.reg.guarda_meta("planilhas", sorted(fila))
            abertas = [m for m in sorted(fila) if not planilha.gerar(self.reg, self.raiz, m)]
            self.reg.guarda_meta("planilhas", abertas)
            return abertas

    def houve_scan(self, dia):
        return bool(self.reg.consulta("SELECT 1 FROM lotes WHERE quando LIKE ?", f"{dia.isoformat()}%"))
