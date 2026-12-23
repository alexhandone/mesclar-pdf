# AGENTS.md — contexto do projeto Mesclar PDF

Programa Windows (tkinter) com duas funções, em um único arquivo: `mesclar_pdf.py`.
Repositório: https://github.com/alexhandone/mesclar-pdf (privado). Branch única: `main`.

## Funções

1. **Intercalar por chave** (aba 1): junta 2 PDFs de 1 página por documento, em pares Doc 1, Doc 2, Doc 1, Doc 2..., pareados por um número-chave.
   - Uso real: CT-e (Doc 1, PDF com texto, chave `DECL 000034772`) + DACE (Doc 2, PDF só imagem, cabeçalho `Nº 34772`). A chave é o número sem prefixo e sem zeros à esquerda.
   - Ordem pela chave do Doc 1 (crescente ou decrescente).
   - Valida antes de gravar: chave não achada, chave repetida, página sem par. Nunca grava arquivo incompleto.
2. **Juntar vários PDFs** (aba 2): concatena N PDFs na ordem da lista. Sem OCR, sem recompressão (`insert_pdf`, `garbage=0`, `deflate=False`).

## Mapa do código (`mesclar_pdf.py`)

- Constantes: `PADRAO_DOC1`, `PADRAO_DOC2` (regex, grupo 1 = número), `REGIAO_OCR`, `DPI_OCR`, `CHUNK`.
- `ler_chaves(...)`: 1) texto da página; 2) OCR rápido (só recognition, em região marcada pelo usuário); 3) OCR completo em `ProcessPoolExecutor` para o que sobrar.
- `mesclar(...)`: pareia, valida, ordena, grava com `insert_pdf` + `select()` (3x mais rápido e 35% menor que o método antigo).
- `juntar(arquivos, saida, progresso, cancelar)`: aba 2.
- `interface()`: toda a GUI. Funções aninhadas. `trabalho(args, kw, fn)` roda `mesclar` ou `juntar` numa thread e devolve resultado por `queue`; `checar()` consome a fila a cada 150 ms. Barra, Cancelar e log são comuns às duas abas.
- CLI (sem janela): `--cli doc1 doc2 saida [x0,y0,x1,y1]` e `--juntar saida a.pdf b.pdf ...`. O status vai para `saida + ".log.txt"`.

## Comandos

```
pip install -r requirements.txt pyinstaller
python mesclar_pdf.py                      # abre a janela
pyinstaller --noconfirm --onedir --windowed --name MesclarPDF --collect-data rapidocr_onnxruntime mesclar_pdf.py
```

- Saída do build: `dist\MesclarPDF\` (zip dessa pasta = o que vai na Release). `dist/`, `build/`, `*.spec`, `*.pdf` e `*.log.txt` estão no `.gitignore`.
- Opcional, reduz o tamanho: `--exclude-module matplotlib --exclude-module scipy --exclude-module pandas --exclude-module IPython --exclude-module pytest --exclude-module setuptools --exclude-module torch --exclude-module sympy`.
- Testado com Python 3.11. Dependências: `pymupdf`, `rapidocr-onnxruntime`.

## Decisões e lições (não óbvias pelo código)

- **`--onedir`, não `--onefile`**: onefile levava 20 a 120 s para abrir. Onedir abre em 1 a 3 s. O exe precisa da pasta `_internal` ao lado.
- **OCR**: RapidOCR com `use_cls=False`. Paralelismo ajustado: 4 workers x 3 threads (`intra_op_num_threads`, `inter_op_num_threads=1`). Mais threads por worker deixa mais lento (oversubscription).
- **OCR completo** ≈ 0,9 s/página (898 páginas ≈ 14 min). **OCR rápido** (usuário arrasta um retângulo em volta da chave; só recognition, 200 dpi) ≈ 0,04 s/página (898 pares ≈ 85 s). Se o OCR rápido falhar em uma página, ela cai no OCR completo; se 20 páginas seguidas falharem, desiste do modo rápido.
- Marcar a chave só vale para o documento que é imagem. A marcação some ao trocar o documento no seletor.
- `get_pixmap(dpi=...)` exige `int`. Já deu `TypeError` com `float`.
- O exe grava só onde o usuário tem permissão: a GUI testa escrita na pasta de saída e abre "Salvar como" se falhar.
- `juntar`: arquivo corrompido ou com senha para o processo e informa o nome. Nada é gravado.
- Desempenho medido (i5-1334U, 12 CPUs lógicas): juntar 2 PDFs de 1.796 páginas e 611 MB ≈ 3 s; 300 arquivos de 1 página ≈ 2,5 s.

## Como testar (sem cliques)

- Lógica: `python mesclar_pdf.py --juntar saida.pdf a.pdf b.pdf` e `--cli`. Compare o texto das páginas com o original com PyMuPDF.
- GUI: script que faz monkeypatch de `tkinter.filedialog`/`messagebox`, sobrescreve `tk.Tk.mainloop` e chama `.invoke()` nos botões achados por texto (varrendo `winfo_children`). Use `python -X utf8`.
- Dados reais (PDFs de 898 páginas) não estão no repositório.

## Não verificado

- Cliques reais de mouse na GUI (inclusive o marcador de região e as abas do exe).
- O exe em PC limpo, sem Python (pode faltar o VC++ Redistributable).
- PDF protegido por senha na aba 2 (código existe, não foi exercitado).
- O zip baixado da Release (testado só o `dist\` local).
- O exe não é assinado: o antivírus pode alertar.

## Versionamento e publicação

- Remoto por SSH: `git@github.com:alexhandone/mesclar-pdf.git`.
- Identidade git **só neste repositório**: `alexhandone` / `alexhandone@users.noreply.github.com`. Não use a identidade git global ou corporativa.
- Commits terminam com `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Releases: `gh` portátil em `C:\Users\alexsandro.silva\Tools\gh\bin\gh.exe` (fora do PATH, já autenticado como `alexhandone`). Exemplo: `gh release create vX.Y dist/MesclarPDF.zip --title "..." --notes "..."`.
- Releases existentes: `v1.0` (intercalar por chave), `v1.1` (aba Juntar vários PDFs).
- Gere o zip com `Compress-Archive -Path dist\MesclarPDF -DestinationPath dist\MesclarPDF.zip`.

## Preferências do usuário

- Português, respostas curtas e objetivas, começando pela resposta.
- Pedir confirmação antes de publicar (push, Release) ou de ação destrutiva.
- Não mudar permissões de pastas somente leitura. Gravar a saída em outro local.
- Dados pessoais (e-mail etc.) não vão em commits, README nem serviços externos.
