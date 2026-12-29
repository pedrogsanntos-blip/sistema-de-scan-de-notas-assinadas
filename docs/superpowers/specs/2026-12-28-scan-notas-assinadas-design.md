# Arquivo de notas assinadas: desenho do sistema

Situação: aprovado em 28/12/2026.

## Objetivo
A loja perde notas assinadas e isso atrapalha o fechamento mensal. O sistema guarda todas em pastas por cliente no PC e mostra quais estão assinadas.

## Como será usado
1. Sábado às 12h, o PC mostra o lembrete "Hora de escanear as notas da semana".
2. Alguém coloca as notas na Brother DCP-L5652DN e escaneia para a pasta `Entrada`.
3. O programa percebe os arquivos novos e processa sozinho. Funciona em qualquer dia.
4. No fim, mostra um resumo: assinadas, não assinadas, a conferir e repetidas.
5. A pessoa compara a quantidade de folhas com o resumo e resolve as notas em `Conferir`.
6. Se nada for escaneado até as 13h de sábado, o lembrete se repete.

## O que é lido
| Campo | Regra |
|---|---|
| Tipo | A: "CLIENTE", "TOTAIS DE SERVIÇOS". B: "DESTINATÁRIO", "OBSERVAÇÕES" |
| Número | 10 dígitos após "Nº"; mantém os zeros à esquerda |
| Cliente | Nome/razão social no topo, confirmado pelo nome sob a linha de assinatura |
| CNPJ/CPF | O do cliente, nunca o da loja; validado pelos dígitos verificadores |
| Total | Linha "TOTAL", confirmada pelos outros totais iguais na nota |
| Data | A: data do cabeçalho. B: campo "Criação" |
| Páginas | "Página X de Y"; páginas da mesma nota são reunidas em um PDF |

Leitura duvidosa ou campos que não se confirmam: a nota vai para `Conferir`.

## Assinatura
- A área é localizada pela linha acima do nome repetido no fim da nota, pois sua altura muda com a quantidade de itens.
- Texto impresso e linha são descontados; mede-se o que sobra de escrita na área.
- Resultado: ASSINADA, NAO ASSINADA ou dúvida (vai para `Conferir`).
- Detecta a presença de escrita, não a autenticidade.

## Arquivos
```
Notas/
  Entrada/
  Originais/            scans sem alteração
  Conferir/
  2026-12/
    Resumo 2026-12.xlsx
    JOSE DA SILVA TESTE/
      0090004001_270,05_ASSINADA.pdf
```
- O mês é o da venda, não o do scan.
- O PDF arquivado recebe um selo no topo: verde ASSINADA ou vermelho NÃO ASSINADA.
- Clientes são distinguidos pelo CNPJ/CPF; nomes iguais recebem o documento no nome da pasta.
- Caracteres proibidos no Windows são trocados no nome.

## Repetidas
Mesmo número é a mesma venda, seja do tipo A ou B. Ela conta uma vez e fica ASSINADA se qualquer cópia estiver assinada. Nenhuma cópia é apagada. Mesmo número com cliente ou total diferente vai para `Conferir`.

## Planilha mensal
Número, data, cliente, CNPJ/CPF, total, tipo, situação e arquivo. Não assinadas em vermelho. Uma segunda aba lista números ausentes na sequência como "verificar": podem ser vendas canceladas ou pagas à vista.

## Conferência
Tela simples com a imagem da nota, os campos lidos para corrigir e os botões Assinada / Não assinada / Salvar.

A primeira nota de cada cliente novo sempre passa pela conferência; o nome salvo vira o padrão daquele CNPJ/CPF e libera as outras notas dele.

## Recomeçar
`RECOMECAR.bat` move tudo (menos `Entrada`) para uma pasta antiga datada e devolve os scans originais para a `Entrada`. Nada é apagado.

## Abordagens
- **Leitura no PC (escolhida):** texto impresso e campos fixos; sem custo por nota e dados na loja. Scan ruim vai para conferência.
- **IA na internet:** tolera melhor scan ruim, mas tem custo e envia dados de clientes para fora.
- **Entrada:** pasta monitorada em vez de o programa comandar o scanner, porque alguém já estará na máquina e depende menos do driver.

## Fora do escopo
Validar autenticidade da assinatura, integrar com o sistema de vendas, backup automático.

## O sistema não pode
Apagar scans, chutar um campo duvidoso ou marcar como assinada uma nota em dúvida.

## Suposições a confirmar
- PC com Windows, ligado aos sábados.
- Impressora na mesma rede ou ligada ao PC, escaneando em PDF a 300 dpi para a pasta.
- Numeração única para os dois tipos.

## Testes
- Notas geradas dos dois modelos: com e sem assinatura, tortas, com várias páginas, repetidas.
- A detecção só é considerada pronta após testes com notas reais assinadas e escaneadas na loja.
- Instalação e lembrete testados no PC da loja.

## A critério de quem constrói
Python, leitor de texto Tesseract em português, instalador para Windows e detalhes visuais.
