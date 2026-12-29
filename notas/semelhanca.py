"""Reconhece um cliente ja cadastrado comparando nome, CNPJ/CPF, telefone, email e endereco."""
import re

from .leitura import parecido

ROTULOS = {"nome": "nome", "doc": "CNPJ/CPF", "telefone": "telefone", "email": "email", "endereco": "endereço"}


def nomes_iguais(a, b, minimo=.85):
    """Nomes parecidos e com os mesmos numeros: 'CARLITOS - 21' e 'CARLITOS - 22' sao clientes diferentes."""
    numeros = lambda s: re.findall(r"\b\d+\b", s or "")
    return parecido(a or "", b or "") >= minimo and numeros(a) == numeros(b)


def so_pelo_nome(nome, cadastro):
    """Cliente certo quando a nota nao traz CNPJ/CPF legivel. None se nao houver ou se houver mais de um."""
    for minimo in (1.0, .93):
        achados = [c for c in cadastro if nomes_iguais(nome, c["nome"], minimo)]
        if achados:
            return achados[0] if len({c["pasta"] for c in achados}) == 1 and len(achados) == 1 else None
    return None


def _so(s):
    return re.sub(r"[^0-9A-Z]", "", (s or "").upper())


def _doc(lido, cadastrado):
    """2 = igual, 1 = ate dois digitos diferentes (erro de leitura), 0 = outro."""
    a, b = _so(lido), "" if cadastrado.startswith("NOME:") else _so(cadastrado)
    if not a or len(a) != len(b):
        return 0
    erros = sum(x != y for x, y in zip(a, b))
    return 2 if erros == 0 else 1 if erros <= 2 else 0


def coincide(n, c):
    """Lista do que bate entre a nota e o cadastro, para mostrar na tela."""
    r = ["nome"] if nomes_iguais(n["cliente"], c["nome"]) else []
    r += ["doc"] if _doc(n["doc"], c["chave"]) else []
    r += ["telefone"] if n.get("telefone") and _so(n["telefone"]) == _so(c["telefone"]) else []
    r += [k for k in ("email", "endereco") if len(_so(n.get(k))) > 7 and parecido(n[k], c[k] or "") >= .85]
    return [ROTULOS[k] for k in r]


def procurar(n, doc_ok, cadastro):
    """Devolve (cliente certo ou None, lista de parecidos).

    So decide sozinho com o CNPJ/CPF batendo ou com varias provas juntas. CNPJ/CPF valido e
    diferente nunca e unido sozinho: pode ser filial, parente ou homonimo.
    """
    certos, parecidos = [], []
    for c in cadastro:
        nome = parecido(n["cliente"] or "", c["nome"])
        d = _doc(n["doc"], c["chave"])
        contatos = len(set(coincide(n, c)) & {"telefone", "email", "endereço"})
        if doc_ok:
            certo = d == 2 and (nomes_iguais(n["cliente"], c["nome"]) or nome >= .6 and contatos)
        else:
            certo = (nomes_iguais(n["cliente"], c["nome"]) and (d or contatos >= 2) and not c["chave"].startswith("NOME:")
                     and (d or not _so(n["doc"]) or contatos == 3))
        if certo:
            certos.append(c)
        if nome >= .85 or d == 2 or nome >= .6 and (d or contatos) or contatos >= 2:
            parecidos.append((d * 2 + contatos + nome * 2, c))
    # dois clientes possiveis (matriz e filial, por exemplo): uma pessoa escolhe
    unico = certos[0] if len(certos) == 1 else None
    return unico, [c for _, c in sorted(parecidos, key=lambda t: -t[0])]
