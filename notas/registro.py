"""Registro local (SQLite) de tudo que ja foi escaneado."""
import json
import sqlite3
from contextlib import contextmanager

ESQUEMA = """
CREATE TABLE IF NOT EXISTS lotes(id INTEGER PRIMARY KEY, origem TEXT, arquivo TEXT, quando TEXT, estado TEXT DEFAULT 'pendente');
CREATE TABLE IF NOT EXISTS notas(id INTEGER PRIMARY KEY, lote INTEGER, folhas TEXT, giros TEXT, numero TEXT, data TEXT, cliente TEXT,
  doc TEXT, total INTEGER, tipo TEXT, assinatura TEXT, estado TEXT, motivos TEXT, caminho TEXT, UNIQUE(lote, folhas));
CREATE INDEX IF NOT EXISTS notas_numero ON notas(numero);
CREATE TABLE IF NOT EXISTS cadastro(chave TEXT PRIMARY KEY, nome TEXT, pasta TEXT, telefone TEXT DEFAULT '', email TEXT DEFAULT '', endereco TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS meta(chave TEXT PRIMARY KEY, valor TEXT);
"""
CAMPOS = ("lote", "folhas", "giros", "numero", "data", "cliente", "doc", "total", "tipo", "assinatura", "estado", "motivos", "caminho",
          "telefone", "email", "endereco")


class Registro:
    def __init__(self, caminho):
        self.caminho = str(caminho)
        with self.abrir() as c:
            c.executescript(ESQUEMA)
            # bases criadas por versoes anteriores
            tem = {r["name"] for r in c.execute("PRAGMA table_info(notas)")}
            for col in ("telefone", "email", "endereco"):
                if col not in tem:
                    c.execute(f"ALTER TABLE notas ADD COLUMN {col} TEXT")
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='clientes'").fetchone():
                c.execute("INSERT OR IGNORE INTO cadastro(chave, nome, pasta) SELECT chave, nome, pasta FROM clientes")

    @contextmanager
    def abrir(self):
        c = sqlite3.connect(self.caminho, timeout=20)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    def consulta(self, sql, *args):
        with self.abrir() as c:
            return [dict(r) for r in c.execute(sql, args)]

    def executa(self, sql, *args):
        with self.abrir() as c:
            return c.execute(sql, args).lastrowid

    def nova_nota(self, **v):
        return self.executa(f"INSERT INTO notas({','.join(CAMPOS)}) VALUES({','.join('?' * len(CAMPOS))})", *(v.get(k) for k in CAMPOS))

    def altera_nota(self, id_, **v):
        self.executa(f"UPDATE notas SET {','.join(k + '=?' for k in v)} WHERE id=?", *v.values(), id_)

    def meta(self, chave, padrao=None):
        r = self.consulta("SELECT valor FROM meta WHERE chave=?", chave)
        return json.loads(r[0]["valor"]) if r else padrao

    def guarda_meta(self, chave, valor):
        self.executa("INSERT INTO meta VALUES(?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor", chave, json.dumps(valor))
