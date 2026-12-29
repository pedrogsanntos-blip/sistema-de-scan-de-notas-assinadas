# Notas Assinadas Implementation Plan

> Execução: nativa, nesta sessão (superpowers:executing-plans).

**Goal:** Programa Windows que separa scans de recibos por mês e cliente e indica se estão assinados.

**Architecture:** Uma pasta `Entrada` é monitorada. Cada lote passa por imagem → leitura → assinatura → arquivo. SQLite guarda o registro; planilha e telas saem dele.

**Tech Stack:** Python 3.12, Tesseract 5 (por), OpenCV, pypdfium2, pypdf, reportlab, openpyxl, tkinter.

**Spec:** `docs/superpowers/specs/2026-12-28-scan-notas-assinadas-design.md`

## Global Constraints
- Nunca apagar um scan; original sempre em `Originais`.
- Dúvida nunca vira ASSINADA; vai para `Conferir`.
- Nome: `0090004001_270,05_ASSINADA.pdf` ou `..._NAO ASSINADA.pdf`.
- Pasta: `AAAA-MM/CLIENTE/`, mês da venda. Tudo local, sem rede.
- Testes usam clientes fictícios, nunca dados reais.

## Review Focus
1. Folha de cabeça para baixo: é lida e arquivada na posição certa.
2. Risco vertical de sujeira do scanner: não conta como assinatura.
3. Observação impressa acima da linha: não conta como assinatura.
4. Queda de energia no meio do lote: retoma sem perder nem repetir notas.
5. Planilha aberta no Excel: avisa e tenta de novo, sem travar.

## Tasks
- [x] **1. Gerador de notas de teste** `tests/gerador.py`: `nota(tipo, numero, cliente, doc, itens, assinatura, obs, ...) -> bytes` (PDF) e `escanear(pdf, angulo, ruido, ...) -> bytes`.
- [x] **2. Imagem e OCR** `notas/imagem.py`, `notas/ocr.py`: `paginas(caminho) -> list[ndarray]`, `endireitar(img)`, `sem_linhas(img)`, `palavras(img, psm) -> list[Palavra]`.
- [x] **3. Leitura** `notas/leitura.py`: `ler_pagina(img) -> Pagina` com tipo, numero, cliente, doc, total (centavos), data, pagina X/Y, giro, motivos. Testes: tipos A e B, torta, invertida, CNPJ inválido, folha desconhecida.
- [x] **4. Assinatura** `notas/assinatura.py`: `verificar(img, palavras) -> ASSINADA | NAO ASSINADA | DUVIDA`. Testes: assinada, em branco, rubrica pequena, risco do scanner, observação impressa, linha ausente.
- [x] **5. Arquivo** `notas/registro.py`, `notas/arquivo.py`: `Arquivo(raiz).processar(caminho) -> Resumo`, `retomar()`, `resolver(id, campos)`, `descartar(id)`. Testes: pastas e nomes, selo, várias páginas, repetidas, conflito, retomada, arquivo ilegível.
- [x] **6. Planilha** `notas/planilha.py`: `gerar(registro, raiz, mes)`; abas Notas e Verificar. Testes: conteúdo, faltantes, arquivo bloqueado.
- [x] **7. Programa** `notas/app.py`, `notas/agenda.py`: janela, conferência, resumo, lembrete de sábado às 12h e 13h. `deve_lembrar(agora, estado, houve_scan) -> bool` testada com horários.
- [x] **8. Instalação** `INSTALAR.bat`, `instalar.ps1`, `LEIA-ME.txt`, `requirements.txt`. Conferir sintaxe e disponibilidade dos pacotes para Windows.
- [x] **9. Verificação final** com os dois PDFs reais, fora dos testes salvos, e revisão completa.
