"""Planilha do mes, para o fechamento."""
import os
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .assinatura import ASSINADA


def vendas(reg, mes):
    """Uma linha por venda (numero e valor): assinada se qualquer copia estiver assinada."""
    por_numero = {}
    for n in reg.consulta("SELECT * FROM notas WHERE estado='arquivada' AND data LIKE ? ORDER BY numero, id", mes + "%"):
        v = por_numero.setdefault((n["numero"], n["total"]), {**n, "copias": 0})
        copias = v["copias"] + 1
        if n["assinatura"] == ASSINADA and v["assinatura"] != ASSINADA:
            v.update(n)
        v["copias"] = copias
    return list(por_numero.values())


def faltantes(reg, mes):
    """Intervalos (de, ate) sem nota entre o primeiro e o ultimo numero do mes."""
    do_mes = [int(v["numero"]) for v in vendas(reg, mes)]
    if not do_mes:
        return []
    todos = sorted({int(r["numero"]) for r in reg.consulta("SELECT DISTINCT numero FROM notas WHERE numero<>'' AND estado<>'descartada'")})
    todos = [n for n in todos if min(do_mes) <= n <= max(do_mes)]
    return [(a + 1, b - 1) for a, b in zip(todos, todos[1:]) if b - a > 1]


def _aba(ws, titulos, larguras):
    ws.append(titulos)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F5E3B")
    for i, l in enumerate(larguras, 1):
        ws.column_dimensions[get_column_letter(i)].width = l
    ws.freeze_panes = "A2"


def gerar(reg, raiz, mes):
    """Devolve False se a planilha estiver aberta e nao puder ser regravada."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Notas"
    _aba(ws, ["Número", "Data", "Cliente", "CNPJ/CPF", "Total (R$)", "Modelo", "Situação", "Cópias", "Arquivo"], [14, 12, 42, 21, 13, 9, 16, 9, 34])
    for v in vendas(reg, mes):
        ok = v["assinatura"] == ASSINADA
        ws.append([v["numero"], date.fromisoformat(v["data"]), v["cliente"], v["doc"], v["total"] / 100, v["tipo"],
                   "ASSINADA" if ok else "NÃO ASSINADA", v["copias"], v["caminho"].rsplit("/", 1)[-1]])
        linha = ws[ws.max_row]
        for i in (0, 2, 3):
            linha[i].data_type = "s"
        linha[1].number_format = "DD/MM/YYYY"
        linha[4].number_format = "#,##0.00"
        linha[8].hyperlink = v["caminho"].split("/", 1)[1].replace("#", "%23")
        linha[8].font = Font(color="0563C1", underline="single")
        if not ok:
            for c in linha[:8]:
                c.fill = PatternFill("solid", fgColor="F8CBAD")
            linha[6].font = Font(bold=True, color="C00000")
    ws.auto_filter.ref = ws.dimensions
    v2 = wb.create_sheet("Verificar")
    _aba(v2, ["De", "Até", "Quantidade", "Observação"], [14, 14, 12, 70])
    for a, b in faltantes(reg, mes):
        v2.append([f"{a:010d}", f"{b:010d}", b - a + 1, "Não escaneada. Pode ser venda cancelada, à vista ou nota perdida."])
    destino = raiz / mes / f"Resumo {mes}.xlsx"
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_name(f"~{mes}.tmp")
    wb.save(tmp)
    try:
        os.replace(tmp, destino)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        return False
    return True
