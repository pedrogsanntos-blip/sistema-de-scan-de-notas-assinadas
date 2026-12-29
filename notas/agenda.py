"""Regra do lembrete: sabado as 12h e, se ninguem escaneou, de novo as 13h."""

SABADO = 5


def deve_lembrar(agora, ja_avisados, houve_scan):
    """Devolve a marca do aviso a mostrar agora, ou None."""
    if agora.weekday() != SABADO or houve_scan or not 12 <= agora.hour < 18:
        return None
    marca = f"{agora:%Y-%m-%d} {12 if agora.hour == 12 else 13}h"
    return None if marca in ja_avisados else marca
