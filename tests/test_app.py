from datetime import date, datetime
from notas.agenda import deve_lembrar
from notas.app import ler_data, ler_valor, frase
from notas.arquivo import Resumo


def test_lembrete():
    sab = lambda h, m=0: datetime(2026, 12, 19, h, m)
    assert deve_lembrar(sab(11, 59), [], False) is None
    assert deve_lembrar(sab(12), [], False) == "2026-12-19 12h"
    assert deve_lembrar(sab(12, 30), ["2026-12-19 12h"], False) is None
    assert deve_lembrar(sab(13), ["2026-12-19 12h"], False) == "2026-12-19 13h"
    assert deve_lembrar(sab(13), ["2026-12-19 12h"], True) is None
    assert deve_lembrar(sab(15), ["2026-12-19 12h", "2026-12-19 13h"], False) is None
    assert deve_lembrar(sab(20), [], False) is None
    assert deve_lembrar(datetime(2026, 12, 18, 12), [], False) is None


def test_valores_digitados():
    assert [ler_valor(s) for s in ("270,05", "R$ 1.234,5", "1234", "270.05", "", "abc", "1.23,00")] == [27005, 123450, 123400, None, None, None, None]
    assert ler_data("19/12/2026") == date(2026, 12, 19) and ler_data("31/02/2026") is None


def test_frase():
    s = frase(Resumo(folhas=5, notas=3, assinadas=1, nao_assinadas=1, conferir=1, brancas=1))
    assert "4 folha(s)" in s and "1 para conferir" in s
    assert "abrir" in frase(Resumo(erros=["Não consegui abrir x"]))


def test_motivos_ocupam_pouco():
    from notas.app import resumir_motivos
    assert resumir_motivos(["Número não confirmado", "Total não confirmado", "Assinatura em dúvida"]) == "• Confira: Número, Total\n• Assinatura em dúvida"
