"""Janela do programa Notas Assinadas."""
import json
import logging
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import date, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tkinter import messagebox, ttk

import pypdfium2 as pdfium
from PIL import ImageTk

from . import planilha
from .agenda import deve_lembrar
from .arquivo import Arquivo, Resumo, reais
from .assinatura import ASSINADA, NAO_ASSINADA
from .leitura import doc_valido
from .ocr import LeitorAusente

PORTA = 47653
VERDE, VERMELHO, AMARELO, FUNDO, TEXTO = "#0d7a35", "#b3261e", "#9a6700", "#f5f6f4", "#1d2a22"
log = logging.getLogger("notas")


def pasta_raiz():
    if os.environ.get("NOTAS_PASTA"):
        return Path(os.environ["NOTAS_PASTA"])
    cfg = Path(__file__).resolve().parent.parent / "config.json"
    if cfg.exists():
        return Path(json.loads(cfg.read_text(encoding="utf-8-sig"))["pasta"])
    return Path("C:/Notas") if os.name == "nt" else Path.home() / "Notas"


def abrir(caminho):
    if os.name == "nt":
        os.startfile(caminho)
    else:
        subprocess.Popen(["xdg-open", str(caminho)])


def ler_valor(s):
    s = re.sub(r"[R$\s]", "", s)
    if not re.fullmatch(r"(\d+|\d{1,3}(\.\d{3})+)(,\d{1,2})?", s):
        return None
    inteiro, _, cent = s.replace(".", "").partition(",")
    return int(inteiro) * 100 + int((cent + "00")[:2])


def mes_br(m):
    return f"{m[5:]}/{m[:4]}"


def mes_iso(m):
    return f"{m[3:]}-{m[:2]}"


def ler_data(s):
    try:
        return datetime.strptime(s.strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


def frase(r):
    if not r.notas:
        return "\n".join(r.erros) or "Nenhuma nota encontrada no scan."
    partes = [f"{r.assinadas} assinada(s)", f"{r.nao_assinadas} não assinada(s)", f"{r.conferir} para conferir"]
    s = f"{r.folhas - r.brancas} folha(s) escaneada(s), {r.notas} nota(s):\n" + ", ".join(partes) + "."
    if r.repetidas:
        s += f"\n{r.repetidas} já tinha(m) sido escaneada(s) antes."
    if r.brancas:
        s += f"\n{r.brancas} folha(s) ou verso(s) em branco ignorado(s)."
    if r.preto_branco:
        s += ("\n\nATENÇÃO: o scan veio em preto e branco puro, e as letras saem falhadas. "
              "Na impressora, escolha tons de cinza (ou cor) e 300 dpi: muito menos notas vão para conferir.")
    if r.planilhas_abertas:
        s += "\nFeche a planilha no Excel para ela ser atualizada: " + ", ".join(r.planilhas_abertas)
    return "\n".join([s, *r.erros])


class Trabalho(threading.Thread):
    """Vigia a pasta Entrada sem travar a janela."""

    def __init__(self, arq, eventos):
        super().__init__(daemon=True)
        self.arq, self.eventos, self.parar = arq, eventos, threading.Event()

    def run(self):
        avisar = lambda feito, total: self.eventos.put(("progresso", feito, total))
        ultima_planilha = 0
        retomar = True
        while not self.parar.is_set():
            espera = 2
            try:
                r = Resumo()
                if retomar:
                    r = self.arq.retomar(avisar)
                    revisao = self.arq.revisar(lambda feito, total: self.eventos.put(("relendo", feito, total)))
                    self.eventos.put(("revisado", revisao))
                    retomar = False
                for f in self.arq.novos():
                    self.eventos.put(("progresso", 0, 0))
                    r.soma(self.arq.processar(f, avisar))
                if r.folhas or r.erros:
                    self.eventos.put(("pronto", r))
                if time.monotonic() - ultima_planilha > 30:
                    ultima_planilha = time.monotonic()
                    if self.arq.reg.meta("planilhas", []):
                        self.arq.atualizar_planilhas()
            except LeitorAusente as e:
                self.eventos.put(("erro", str(e)))
                retomar, espera = True, 60
            except Exception as e:
                log.exception("falha no processamento")
                self.eventos.put(("erro", f"Algo deu errado: {e}\nNada foi perdido. Vou tentar de novo em 1 minuto."))
                retomar, espera = True, 60
            self.parar.wait(espera)


class Janela(tk.Tk):
    def __init__(self, arq, servidor=None):
        super().__init__()
        self.arq, self.servidor, self.eventos = arq, servidor, queue.Queue()
        self.tela_conferir = self.tela_mesclar = None
        self.title("Notas Assinadas")
        self.geometry("860x500")
        self.minsize(800, 460)
        self.configure(bg=FUNDO)
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=FUNDO, foreground=TEXTO, font=("Segoe UI", 11))
        s.configure("TButton", padding=(14, 9), background="#ffffff")
        s.configure("Forte.TButton", background=VERDE, foreground="#ffffff", font=("Segoe UI", 11, "bold"))
        s.map("Forte.TButton", background=[("disabled", "#c9d2cb"), ("active", "#0a6029")])
        s.configure("TEntry", padding=6, fieldbackground="#ffffff")
        s.configure("TCombobox", padding=5)
        s.map("TCombobox", fieldbackground=[("readonly", "#ffffff")], selectbackground=[("readonly", "#ffffff")], selectforeground=[("readonly", TEXTO)])

        corpo = ttk.Frame(self, padding=24)
        corpo.pack(fill="both", expand=True)
        ttk.Label(corpo, text="Notas Assinadas", font=("Segoe UI", 20, "bold")).pack(anchor="w")
        ref = ttk.Frame(corpo)
        ref.pack(anchor="w", pady=(6, 14))
        ttk.Label(ref, text="Mês de referência:").pack(side="left")
        self.mes = ttk.Combobox(ref, state="readonly", width=10, font=("Segoe UI", 11))
        self.mes.pack(side="left", padx=8)
        self.mes.bind("<<ComboboxSelected>>", lambda _: self.atualizar())
        self.mes_atual = f"{date.today():%Y-%m}"
        self.mes.set(mes_br(self.mes_atual))
        quadro = ttk.Frame(corpo)
        quadro.pack(fill="x")
        self.numeros = {}
        for i, (k, titulo, cor) in enumerate((("ok", "Assinadas", VERDE), ("nao", "Não assinadas", VERMELHO), ("conf", "Para conferir (todos os meses)", AMARELO))):
            quadro.columnconfigure(i, weight=1, uniform="n")
            c = tk.Frame(quadro, bg="#ffffff", padx=16, pady=12, highlightthickness=1, highlightbackground="#d9ded9")
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 6, 0 if i == 2 else 6))
            self.numeros[k] = tk.Label(c, text="0", font=("Segoe UI", 28, "bold"), fg=cor, bg="#ffffff")
            self.numeros[k].pack(anchor="w")
            tk.Label(c, text=titulo, font=("Segoe UI", 11), fg=TEXTO, bg="#ffffff").pack(anchor="w")
        self.situacao = ttk.Label(corpo, text="Pronto. Escaneie as notas para a pasta Entrada.", wraplength=790, justify="left")
        self.situacao.pack(anchor="w", pady=(18, 6))
        self.barra = ttk.Progressbar(corpo)
        botoes = ttk.Frame(corpo)
        botoes.pack(side="bottom", fill="x")
        self.b_conferir = ttk.Button(botoes, text="Conferir notas", style="Forte.TButton", command=self.conferir)
        self.b_conferir.pack(side="left")
        ttk.Button(botoes, text="Abrir pasta", command=lambda: abrir(self.arq.raiz)).pack(side="left", padx=8)
        ttk.Button(botoes, text="Planilha do mês", command=self.planilha).pack(side="left")
        ttk.Button(botoes, text="Mesclar notas", command=self.mesclar).pack(side="left", padx=8)
        ttk.Button(botoes, text="Sair", command=self.sair).pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self.iconify)      # fechar so minimiza: precisa continuar vigiando
        self.atualizar()
        self.trabalho = Trabalho(arq, self.eventos)
        self.trabalho.start()
        if servidor:
            threading.Thread(target=self._ouvir, daemon=True).start()
        self.after(300, self._eventos)
        self.after(1500, self._lembrete)

    def _ouvir(self):
        while True:
            try:
                c, _ = self.servidor.accept()
                c.close()
                self.eventos.put(("mostrar",))
            except OSError:
                return

    def atualizar(self):
        hoje = f"{date.today():%Y-%m}"
        if hoje != self.mes_atual:      # virou o mes com o programa aberto
            if self.mes_ref() == self.mes_atual:
                self.mes.set(mes_br(hoje))
            self.mes_atual = hoje
        self.mes.config(values=[mes_br(m) for m in sorted({hoje, *self.arq.meses()}, reverse=True)])
        vs = planilha.vendas(self.arq.reg, self.mes_ref())
        ok, conf = sum(v["assinatura"] == ASSINADA for v in vs), len(self.arq.pendentes())
        for k, v in (("ok", ok), ("nao", len(vs) - ok), ("conf", conf)):
            self.numeros[k].config(text=str(v))
        self.b_conferir.config(text=f"Conferir {conf} nota(s)" if conf else "Nada para conferir", state="normal" if conf else "disabled")

    def _eventos(self):
        try:
            while True:
                tipo, *d = self.eventos.get_nowait()
                if tipo == "progresso":
                    self.barra.pack(fill="x")
                    feito, total = d
                    self.barra.config(maximum=max(total, 1), value=feito)
                    self.situacao.config(text=f"Lendo folha {min(feito + 1, total)} de {total}..." if total else "Scan recebido. Preparando...")
                elif tipo == "relendo":
                    self.barra.pack(fill="x")
                    self.barra.config(maximum=max(d[1], 1), value=d[0])
                    self.situacao.config(text=f"Programa atualizado. Relendo as notas em dúvida: {d[0]} de {d[1]}...")
                elif tipo == "revisado":
                    self.barra.pack_forget()
                    self.situacao.config(text="Pronto. Escaneie as notas para a pasta Entrada.")
                    self.atualizar()
                    if d[0]:
                        if self.tela_conferir and self.tela_conferir.winfo_exists():
                            self.tela_conferir.recarregar()
                        messagebox.showinfo("Notas relidas", f"Reli as notas com a leitura nova:\n\n{d[0][0]} saíram da conferência e foram guardadas.\n"
                                            f"{d[0][1]} estavam como não assinadas, mas podem ter assinatura em outro lugar da folha. Elas voltaram para você conferir.", parent=self)
                elif tipo == "pronto":
                    self.barra.pack_forget()
                    self.situacao.config(text=f"Último scan, às {datetime.now():%H:%M}: " + frase(d[0]))
                    self.atualizar()
                    if self.tela_conferir and self.tela_conferir.winfo_exists():
                        self.tela_conferir.recarregar()
                    self.mostrar()
                    messagebox.showinfo("Scan pronto", frase(d[0]) + "\n\nCompare com a quantidade de folhas da pilha.", parent=self)
                elif tipo == "erro":
                    self.barra.pack_forget()
                    self.situacao.config(text=d[0])
                elif tipo == "mostrar":
                    self.mostrar()
        except queue.Empty:
            pass
        self.after(300, self._eventos)

    def _lembrete(self):
        try:
            agora = datetime.now()
            avisados = self.arq.reg.meta("lembretes", [])
            marca = deve_lembrar(agora, avisados, self.arq.houve_scan(agora.date()))
            if marca:
                self.arq.reg.guarda_meta("lembretes", (avisados + [marca])[-10:])
                self.mostrar()
                messagebox.showwarning("Hora de escanear", "Hora de escanear as notas assinadas da semana.\n\n"
                                       "Coloque a pilha no alimentador da impressora e escaneie para a pasta Entrada.", parent=self)
        except Exception:
            log.exception("lembrete")
        self.after(20000, self._lembrete)

    def mostrar(self):
        self.deiconify()
        self.lift()
        self.attributes("-topmost", True)
        self.after(400, lambda: self.attributes("-topmost", False))

    def planilha(self):
        mes = self.mes_ref()
        f = self.arq.raiz / mes / f"Resumo {mes}.xlsx"
        if f.exists():
            abrir(f)
        else:
            messagebox.showinfo("Planilha do mês", f"Ainda não há notas guardadas em {mes_br(mes)}.", parent=self)

    def mes_ref(self):
        return mes_iso(self.mes.get())

    def mesclar(self):
        if self.tela_mesclar and self.tela_mesclar.winfo_exists():
            self.tela_mesclar.lift()
        else:
            self.tela_mesclar = Mesclar(self)

    def conferir(self):
        if self.tela_conferir and self.tela_conferir.winfo_exists():
            self.tela_conferir.lift()
        else:
            self.tela_conferir = Conferir(self)

    def sair(self):
        if messagebox.askyesno("Sair", "Com o programa fechado, as notas escaneadas esperam na pasta Entrada e o lembrete de sábado não aparece.\n\nQuer sair mesmo assim?", parent=self):
            self.trabalho.parar.set()
            self.destroy()


class Mesclar(tk.Toplevel):
    """Pesquisa as notas de um cliente e junta as marcadas em um PDF."""
    TODOS = "Todos os meses"

    def __init__(self, janela):
        super().__init__(janela)
        self.janela, self.arq, self._espera = janela, janela.arq, None
        self.title("Mesclar notas")
        l, a = min(900, self.winfo_screenwidth() - 40), min(640, self.winfo_screenheight() - 110)
        self.geometry(f"{l}x{a}+{(self.winfo_screenwidth() - l) // 2}+20")
        self.minsize(720, 400)
        self.configure(bg=FUNDO)
        corpo = ttk.Frame(self, padding=18)
        corpo.pack(fill="both", expand=True)

        filtro = ttk.Frame(corpo)
        filtro.pack(fill="x")
        filtro.columnconfigure(0, weight=1)
        ttk.Label(filtro, text="Cliente, CNPJ/CPF ou número da nota").grid(row=0, column=0, sticky="w")
        ttk.Label(filtro, text="Mês de referência").grid(row=0, column=1, sticky="w", padx=(12, 0))
        self.texto = ttk.Entry(filtro, font=("Segoe UI", 11))
        self.texto.grid(row=1, column=0, sticky="ew")
        self.mes = ttk.Combobox(filtro, state="readonly", width=16, font=("Segoe UI", 11),
                                values=[self.TODOS] + [mes_br(m) for m in sorted({janela.mes_ref(), *self.arq.meses()}, reverse=True)])
        self.mes.set(janela.mes.get())
        self.mes.grid(row=1, column=1, padx=(12, 0), sticky="ns")
        self.so_assinadas = tk.BooleanVar()
        ttk.Checkbutton(corpo, text="Mostrar só as assinadas", variable=self.so_assinadas, command=self.pesquisar).pack(anchor="w", pady=(8, 6))

        baixo = ttk.Frame(corpo)
        baixo.pack(side="bottom", fill="x", pady=(10, 0))
        self.b_mesclar = ttk.Button(baixo, text="Mesclar em um PDF", style="Forte.TButton", command=self.mesclar)
        self.b_mesclar.pack(side="right")
        ttk.Button(baixo, text="Marcar todas", command=lambda: self.marcar(True)).pack(side="left")
        ttk.Button(baixo, text="Desmarcar", command=lambda: self.marcar(False)).pack(side="left", padx=8)
        self.resumo = ttk.Label(baixo)
        self.resumo.pack(side="left", padx=8)

        ttk.Style(self).configure("Treeview", rowheight=30, font=("Segoe UI", 11), fieldbackground="#ffffff", background="#ffffff")
        ttk.Style(self).configure("Treeview.Heading", font=("Segoe UI", 10, "bold"))
        meio = ttk.Frame(corpo)
        meio.pack(fill="both", expand=True)
        self.lista = ttk.Treeview(meio, show="headings", selectmode="browse", columns=("m", "numero", "data", "cliente", "total", "sit"))
        for c, t, larg, lado in (("m", "", 40, "center"), ("numero", "Número", 110, "w"), ("data", "Data", 100, "w"),
                                 ("cliente", "Cliente", 300, "w"), ("total", "Total (R$)", 100, "e"), ("sit", "Situação", 130, "w")):
            self.lista.heading(c, text=t, anchor=lado)
            self.lista.column(c, width=larg, anchor=lado, stretch=c == "cliente")
        self.lista.tag_configure("nao", foreground=VERMELHO)
        rolagem = ttk.Scrollbar(meio, command=self.lista.yview)
        self.lista.config(yscrollcommand=rolagem.set)
        rolagem.pack(side="right", fill="y")
        self.lista.pack(side="left", fill="both", expand=True)

        self.lista.bind("<ButtonRelease-1>", lambda e: self.trocar(self.lista.identify_row(e.y)) if self.lista.identify_region(e.x, e.y) == "cell" else None)
        self.lista.bind("<space>", lambda _: self.trocar(self.lista.focus()))
        self.texto.bind("<KeyRelease>", self._digitou)
        self.mes.bind("<<ComboboxSelected>>", lambda _: self.pesquisar())
        self.notas, self.marcadas, self._ultima = {}, set(), ""
        self.pesquisar()
        self.texto.focus_set()

    def _digitou(self, _):
        if self.texto.get() == self._ultima:      # setas e Tab nao desfazem as marcas
            return
        if self._espera:
            self.after_cancel(self._espera)
        self._espera = self.after(250, self.pesquisar)

    def pesquisar(self):
        self._ultima = self.texto.get()
        mes = None if self.mes.get() == self.TODOS else mes_iso(self.mes.get())
        achadas = [v for v in self.arq.buscar(self._ultima, mes) if v["assinatura"] == ASSINADA or not self.so_assinadas.get()]
        self.notas = {str(v["id"]): v for v in achadas}
        # pesquisa que achou um cliente so: ja vem tudo marcado
        um_cliente = self._ultima.strip() and len({v["cliente"] for v in achadas}) == 1
        self.marcadas = set(self.notas) if um_cliente else set()
        self.lista.delete(*self.lista.get_children())
        for i, v in self.notas.items():
            ok = v["assinatura"] == ASSINADA
            self.lista.insert("", "end", iid=i, tags=() if ok else ("nao",), values=(
                "", v["numero"], f"{date.fromisoformat(v['data']):%d/%m/%Y}", v["cliente"], reais(v["total"]), "Assinada" if ok else "Não assinada"))
        self._mostrar()

    def _mostrar(self):
        for i in self.notas:
            self.lista.set(i, "m", "☑" if i in self.marcadas else "☐")
        total = sum(self.notas[i]["total"] for i in self.marcadas)
        self.resumo.config(text=f"{len(self.marcadas)} de {len(self.notas)} marcadas   R$ {reais(total)}" if self.notas else "Nenhuma nota encontrada")
        self.b_mesclar.config(state="normal" if self.marcadas else "disabled")

    def trocar(self, i):
        if i:
            self.marcadas ^= {i}
            self._mostrar()

    def marcar(self, sim):
        self.marcadas = set(self.notas) if sim else set()
        self._mostrar()

    def mesclar(self):
        ns = [self.notas[i] for i in self.marcadas]
        clientes = sorted({v["cliente"] for v in ns})
        if len(clientes) > 1 and not messagebox.askyesno("Mais de um cliente", "As notas marcadas são de clientes diferentes:\n\n" + "\n".join(clientes[:8])
                                                        + ("\n..." if len(clientes) > 8 else "") + "\n\nMesclar todas no mesmo PDF?", parent=self):
            return
        self.config(cursor="watch")
        self.update_idletasks()
        try:
            pdf = self.arq.mesclar(ns)
        except Exception as e:
            log.exception("mesclar")
            messagebox.showerror("Mesclar notas", f"Não consegui mesclar: {e}", parent=self)
            return
        finally:
            self.config(cursor="")
        if messagebox.askyesno("PDF pronto", f"{len(ns)} nota(s) em um PDF:\n\n{pdf.name}\n\nEstá na pasta Mescladas. Quer abrir agora?", parent=self):
            abrir(pdf)


def resumir_motivos(motivos):
    """Junta os 'nao confirmado' em uma linha so, para o aviso ocupar pouco espaco."""
    fim = " não confirmado"
    campos = [m[:-len(fim)] for m in motivos if m.endswith(fim)]
    linhas = ["Confira: " + ", ".join(campos)] if campos else []
    return "\n".join("• " + m for m in linhas + [m for m in motivos if not m.endswith(fim)])


class Conferir(tk.Toplevel):
    ZOOM_MIN, ZOOM_MAX = 1.0, 4.0

    def __init__(self, janela):
        super().__init__(janela)
        self.janela, self.arq, self.nota, self.foto = janela, janela.arq, None, None
        self.title("Conferir notas")
        # cabe em telas pequenas, descontando a barra de tarefas
        l, a = min(1120, self.winfo_screenwidth() - 40), min(800, self.winfo_screenheight() - 110)
        self.geometry(f"{l}x{a}+{(self.winfo_screenwidth() - l) // 2}+10")
        self.minsize(760, 420)
        self.configure(bg=FUNDO)
        self.zoom, self.sugestao, self.mesmo_que, self._espera = 1.0, None, None, None

        lado = ttk.Frame(self, width=390)
        lado.pack(side="right", fill="y")
        lado.pack_propagate(False)
        self._montar_imagem()
        # botoes sempre visiveis; so os campos rolam
        fixo = ttk.Frame(lado, padding=(18, 8, 18, 14))
        fixo.pack(side="bottom", fill="x")
        self.painel = tk.Canvas(lado, bg=FUNDO, highlightthickness=0)
        rolagem = ttk.Scrollbar(lado, command=self.painel.yview)
        self.painel.config(yscrollcommand=rolagem.set)
        rolagem.pack(side="right", fill="y")
        self.painel.pack(side="left", fill="both", expand=True)
        dentro = ttk.Frame(self.painel, padding=(18, 14, 12, 8))
        item = self.painel.create_window(0, 0, anchor="nw", window=dentro)
        dentro.bind("<Configure>", lambda e: self.painel.config(scrollregion=(0, 0, e.width, e.height)))
        self.painel.bind("<Configure>", lambda e: self.painel.itemconfig(item, width=e.width))

        self.contagem = ttk.Label(dentro, font=("Segoe UI", 15, "bold"))
        self.contagem.pack(anchor="w")
        self.motivo = tk.Label(dentro, bg="#fff3cd", fg="#5c4300", font=("Segoe UI", 10), justify="left", wraplength=310, padx=10, pady=6, anchor="w")
        self.motivo.pack(fill="x", pady=(6, 4))
        self.caixa = tk.Frame(dentro, bg="#e3f0fb", padx=10, pady=8)
        self.texto_sugestao = tk.Label(self.caixa, bg="#e3f0fb", fg="#123f63", font=("Segoe UI", 10), justify="left", wraplength=310, anchor="w")
        self.texto_sugestao.pack(fill="x")
        ttk.Button(self.caixa, text="É este cliente", command=self.usar_sugestao).pack(anchor="w", pady=(6, 0))
        self.campos = {}
        for k, t in (("numero", "Número da nota"), ("cliente", "Nome/razão social"), ("doc", "CNPJ/CPF"), ("total", "Total (R$)"), ("data", "Data da venda")):
            r = ttk.Label(dentro, text=t)
            r.pack(anchor="w", pady=(6, 1))
            self.campos[k] = e = ttk.Entry(dentro, font=("Segoe UI", 11))
            e.pack(fill="x")
            e.bind("<KeyRelease>", lambda _: self.erro.config(text=""))
            e.bind("<FocusIn>", lambda _, r=r: self._mostrar_campo(r))
            if k == "numero":
                self.primeiro = r

        ttk.Label(fixo, text="Assinatura do cliente").pack(anchor="w", pady=(0, 3))
        self.ass = tk.StringVar()
        linha = ttk.Frame(fixo)
        linha.pack(fill="x")
        for v, t, cor in ((ASSINADA, "Assinada", VERDE), (NAO_ASSINADA, "Não assinada", VERMELHO)):
            tk.Radiobutton(linha, text=t, value=v, variable=self.ass, indicatoron=False, font=("Segoe UI", 11, "bold"), fg=cor, bg="#ffffff",
                           selectcolor="#bfe3c8" if v == ASSINADA else "#f3c2be", padx=10, pady=6,
                           command=lambda: self.erro.config(text="")).pack(side="left", expand=True, fill="x", padx=2)
        self.erro = tk.Label(fixo, bg=FUNDO, fg=VERMELHO, font=("Segoe UI", 10), wraplength=340, justify="left")
        self.erro.pack(anchor="w", pady=(4, 0))
        ttk.Button(fixo, text="Salvar e ver a próxima", style="Forte.TButton", command=self.salvar).pack(fill="x", pady=(4, 6))
        fim = ttk.Frame(fixo)
        fim.pack(fill="x")
        ttk.Button(fim, text="Pular", command=self.pular).pack(side="left", expand=True, fill="x", padx=(0, 3))
        ttk.Button(fim, text="Não é nota", command=self.descartar).pack(side="left", expand=True, fill="x", padx=(3, 0))

        # a roda do mouse move o lado em que o ponteiro esta
        self.bind("<MouseWheel>", self._roda)
        self.bind("<Control-MouseWheel>", lambda e: self.mudar_zoom(1.25 if e.delta > 0 else .8, e))
        for tecla, f in (("<Control-plus>", 1.25), ("<Control-equal>", 1.25), ("<Control-KP_Add>", 1.25), ("<Control-minus>", .8), ("<Control-KP_Subtract>", .8), ("<Control-0>", 0)):
            self.bind(tecla, lambda _, f=f: self.mudar_zoom(f))
        self.fila = []
        self.recarregar()

    def _montar_imagem(self):
        area = ttk.Frame(self)
        area.pack(side="left", fill="both", expand=True)
        barra = ttk.Frame(area, padding=(10, 6))
        barra.pack(side="top", fill="x")
        ttk.Button(barra, text="−", width=3, command=lambda: self.mudar_zoom(.8)).pack(side="left")
        self.rotulo_zoom = ttk.Label(barra, text="100%", width=6, anchor="center")
        self.rotulo_zoom.pack(side="left", padx=4)
        ttk.Button(barra, text="+", width=3, command=lambda: self.mudar_zoom(1.25)).pack(side="left")
        ttk.Button(barra, text="Ajustar", command=lambda: self.mudar_zoom(0)).pack(side="left", padx=8)
        ttk.Button(barra, text="Ver topo", command=lambda: self.ver(0)).pack(side="left")
        ttk.Button(barra, text="Ver assinatura", command=lambda: self.ver(1)).pack(side="left", padx=8)
        v, h = ttk.Scrollbar(area), ttk.Scrollbar(area, orient="horizontal")
        self.tela = tk.Canvas(area, bg="#8b918c", highlightthickness=0, cursor="fleur", xscrollcommand=h.set, yscrollcommand=v.set)
        v.config(command=self.tela.yview)
        h.config(command=self.tela.xview)
        h.pack(side="bottom", fill="x")
        v.pack(side="right", fill="y")
        self.tela.pack(side="left", fill="both", expand=True)
        self.tela.bind("<Configure>", self._redesenhar)
        self.tela.bind("<ButtonPress-1>", lambda e: self.tela.scan_mark(e.x, e.y))
        self.tela.bind("<B1-Motion>", lambda e: self.tela.scan_dragto(e.x, e.y, gain=1))

    def _roda(self, e):
        w = self.winfo_containing(e.x_root, e.y_root)
        alvo = self.tela if w is not None and str(w).startswith(str(self.tela)) else self.painel
        if alvo.yview() != (0.0, 1.0):
            alvo.yview_scroll(-1 if e.delta > 0 else 1, "units")

    def _mostrar_campo(self, rotulo):
        """Com Tab, o campo escolhido nunca fica escondido."""
        total = max(1, self.painel.bbox("all")[3])
        cima, baixo = (f * total for f in self.painel.yview())
        if rotulo.winfo_y() < cima or rotulo.winfo_y() + 70 > baixo:
            self.painel.yview_moveto(max(0, rotulo.winfo_y() - 40) / total)

    def mudar_zoom(self, fator, evento=None):
        """fator 0 volta a caber na janela. Mantem no lugar o ponto sob o mouse, ou o centro."""
        novo = 1.0 if not fator else min(self.ZOOM_MAX, max(self.ZOOM_MIN, self.zoom * fator))
        if abs(novo - self.zoom) < .01 and fator:
            return "break"
        px = evento.x if evento and evento.widget is self.tela else self.tela.winfo_width() / 2
        py = evento.y if evento and evento.widget is self.tela else self.tela.winfo_height() / 2
        rx, ry = self.tela.canvasx(px) / self.dim[0], self.tela.canvasy(py) / self.dim[1]
        self.zoom = novo
        self.desenhar()
        self.tela.xview_moveto((rx * self.dim[0] - px) / self.dim[0])
        self.tela.yview_moveto((ry * self.dim[1] - py) / self.dim[1])
        return "break"

    def ver(self, posicao):
        """0 = topo, a direita (numero e data); 1 = parte de baixo (assinatura)."""
        self.tela.yview_moveto(posicao)
        self.tela.xview_moveto(.5 - .5 / self.zoom if posicao else 1)

    def recarregar(self):
        """Atualiza a fila sem mexer na nota que a pessoa esta conferindo."""
        atual = self.nota and self.nota["id"]
        self.fila = self.arq.pendentes()
        if atual in [n["id"] for n in self.fila]:
            self._titulo()
        else:
            self.carregar(self.fila[0] if self.fila else None)

    def _titulo(self):
        n = len(self.fila)
        self.contagem.config(text=f"Faltam {n} notas" if n > 1 else "Falta 1 nota")

    def carregar(self, n):
        self.nota = n
        self.janela.atualizar()
        if not n:
            self.destroy()
            messagebox.showinfo("Conferir notas", "Tudo conferido.", parent=self.janela)
            return
        self._titulo()
        self.motivo.config(text=resumir_motivos(n["motivos"]))
        self.mesmo_que = None
        self.sugestao = self.arq.sugestao(n)
        self._mostrar_sugestao()
        self.painel.yview_moveto(0)
        self.erro.config(text="")
        valores = dict(numero=n["numero"], cliente=n["cliente"], doc=n["doc"], total=reais(n["total"]) if n["total"] is not None else "",
                       data=f"{date.fromisoformat(n['data']):%d/%m/%Y}" if n["data"] else "")
        for k, v in valores.items():
            self.campos[k].delete(0, "end")
            self.campos[k].insert(0, v or "")
        self.ass.set(n["assinatura"] if n["assinatura"] in (ASSINADA, NAO_ASSINADA) else "")
        self.desenhar(inicio=True)

    def _redesenhar(self, _):
        if self._espera:
            self.after_cancel(self._espera)
        self._espera = self.after(200, self.desenhar)

    def desenhar(self, inicio=False):
        if not self.nota:
            return
        larg = int((max(self.tela.winfo_width(), 300) - 20) * self.zoom)
        self.rotulo_zoom.config(text=f"{self.zoom * 100:.0f}%")
        self.foto, y = [], 10
        self.tela.delete("all")
        try:
            pdf = pdfium.PdfDocument((self.arq.raiz / self.nota["caminho"]).read_bytes())
            for pag in pdf:
                im = pag.render(scale=larg / pag.get_width()).to_pil()
                self.foto.append(ImageTk.PhotoImage(im, master=self))
                self.tela.create_image(10, y, anchor="nw", image=self.foto[-1])
                y += im.height + 10
            pdf.close()
        except Exception:
            log.exception("imagem da nota")
            self.tela.create_text(20, 20, anchor="nw", text="Não consegui mostrar a imagem. Ela está na pasta Originais.")
        self.dim = (larg + 20, max(y, 1))
        self.tela.config(scrollregion=(0, 0, *self.dim))
        if inicio:
            # duvida so na assinatura: ja mostra o rodape
            so_assinatura = self.nota["motivos"] == ["Assinatura em dúvida"]
            self.after(250, lambda: self.winfo_exists() and self.ver(1 if so_assinatura else 0))

    def _mostrar_sugestao(self):
        if not self.sugestao:
            self.caixa.pack_forget()
            return
        c, iguais = self.sugestao
        doc = "" if c["chave"].startswith("NOME:") else f"\n{c['chave']}"
        self.texto_sugestao.config(text=f"Parece um cliente já cadastrado:\n{c['nome']}{doc}\nCoincide: {', '.join(iguais) or 'parte do nome'}")
        self.caixa.pack(fill="x", pady=(2, 4), before=self.primeiro)

    def usar_sugestao(self):
        c, _ = self.sugestao
        doc = re.sub(r"[^0-9A-Z]", "", self.campos["doc"].get().upper())
        if not c["chave"].startswith("NOME:"):
            if doc_valido(doc) and doc != re.sub(r"[^0-9A-Z]", "", c["chave"]):
                if not messagebox.askyesno("CNPJ/CPF diferente", f"O documento desta nota é diferente do cadastrado:\n\nNota: {self.campos['doc'].get()}\n"
                                           f"Cadastro: {c['chave']}\n\nPode ser outra filial ou propriedade do mesmo cliente. Guardar as duas na mesma pasta?", parent=self):
                    return
                self.mesmo_que = c["chave"]
            else:
                self.campos["doc"].delete(0, "end")
                self.campos["doc"].insert(0, c["chave"])
        self.campos["cliente"].delete(0, "end")
        self.campos["cliente"].insert(0, c["nome"])
        self.sugestao = None
        self._mostrar_sugestao()

    def salvar(self):
        c = {k: e.get() for k, e in self.campos.items()}
        if c["cliente"].strip() and doc_valido(re.sub(r"[^0-9A-Z]", "", c["doc"].upper())) and not self.mesmo_que and not self.arq.nome_cadastrado(c["doc"]):
            if not messagebox.askyesno("Cliente novo", "Este nome vai valer para todas as notas deste cliente:\n\n"
                                       f"{' '.join(c['cliente'].split()).upper()}\n{c['doc'].strip()}\n\nEstá certo?", parent=self):
                return
        try:
            abertas = self.arq.resolver(self.nota["id"], c["numero"], c["cliente"], c["doc"], ler_valor(c["total"]), ler_data(c["data"]), self.ass.get(), self.mesmo_que)
        except ValueError as e:
            self.erro.config(text=str(e))
            return
        except Exception as e:
            log.exception("salvar conferencia")
            self.erro.config(text=f"Não consegui salvar: {e}")
            return
        if abertas:
            self.janela.situacao.config(text="Feche a planilha no Excel para ela ser atualizada.")
        self.recarregar()

    def pular(self):
        ids = [n["id"] for n in self.fila]
        self.carregar(self.fila[(ids.index(self.nota["id"]) + 1) % len(ids)])

    def descartar(self):
        if messagebox.askyesno("Não é nota", "Tirar esta folha da conferência?\nO scan continua guardado em Originais.", parent=self):
            self.arq.descartar(self.nota["id"])
            self.recarregar()


def main():
    servidor = socket.socket()
    try:
        servidor.bind(("127.0.0.1", PORTA))
        servidor.listen()
    except OSError:       # ja esta aberto: so traz a janela para a frente
        with socket.create_connection(("127.0.0.1", PORTA), 3):
            return
    raiz = pasta_raiz()
    try:
        arq = Arquivo(raiz)
        log.addHandler(RotatingFileHandler(raiz / "programa.log", maxBytes=500_000, backupCount=2, encoding="utf-8"))
        log.setLevel(logging.INFO)
    except Exception as e:
        tk.Tk().withdraw()
        messagebox.showerror("Notas Assinadas", f"Não consegui usar a pasta {raiz}:\n{e}")
        sys.exit(1)
    j = Janela(arq, servidor)
    if "--minimizado" in sys.argv:
        j.iconify()
    j.mainloop()


if __name__ == "__main__":
    main()
