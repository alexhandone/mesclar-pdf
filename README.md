# Mesclar PDF por chave

Programa para Windows que junta dois PDFs em um só, intercalando as páginas: uma página do Documento 1, a página correspondente do Documento 2, e assim por diante. O par é encontrado por um **número-chave** que existe nos dois documentos.

Exemplo de uso: CT-e (Documento 1, PDF com texto) e DACE (Documento 2, PDF em imagem). No CT-e, o campo "No DOCUMENTO" traz `DECL 000034772`. No DACE, o cabeçalho traz `Nº 34772`. A chave é `34772`: o programa ignora o prefixo e os zeros à esquerda.

## Como funciona

1. Lê a chave de cada página do Documento 1 e do Documento 2.
   - Página com texto: leitura direta.
   - Página sem texto (imagem): OCR ([RapidOCR](https://github.com/RapidAI/RapidOCR), roda offline).
2. Pareia as páginas pela chave.
3. Ordena pela chave do Documento 1 (crescente ou decrescente).
4. Gera um PDF com os pares em sequência: Doc 1, Doc 2, Doc 1, Doc 2...

Cada PDF deve ter **uma página por documento**. Antes de gerar o arquivo, o programa confere o pareamento. Ele para e lista o problema se houver chave não encontrada, chave repetida ou página sem par. Não gera arquivo incompleto.

## Usar o executável

1. Baixe `MesclarPDF.zip` na página de [Releases](../../releases) e extraia a pasta inteira.
2. Abra `MesclarPDF\MesclarPDF.exe`. Não precisa instalar nada.
3. Escolha a pasta com os PDFs, o Documento 1 (vem primeiro) e o Documento 2 (vem em segundo).
4. Escolha a ordem e confira o arquivo de saída.
5. Clique em **Executar**.

As janelas têm duas abas: **Intercalar por chave** (esta) e **Juntar vários PDFs** (seção abaixo).

Requisitos: Windows 10 ou 11, 64 bits. O antivírus pode alertar, porque o executável não é assinado.

### OCR rápido (recomendado para PDF em imagem)

No documento que é imagem, clique em **Marcar chave (OCR rápido)**. Aparece a primeira página: arraste um retângulo bem justo em volta do número-chave (só essa linha) e confirme. O programa passa a ler só essa região. Se a leitura falhar em alguma página, ela cai no OCR completo.

Sem a marcação, o programa usa o OCR completo, que funciona, mas é bem mais lento.

Medido em uma máquina de teste, com 898 pares (um PDF com texto, outro em imagem):

| Modo | Tempo |
|---|---|
| OCR completo | cerca de 14 min |
| OCR rápido | cerca de 85 s |

Marque só o documento que é imagem. Em documento com texto a marcação é ignorada. A marcação some se você trocar o documento no seletor.

### Opções avançadas

Ficam recolhidas na janela. Servem para outros tipos de documento:

- **Padrão da chave** de cada documento: expressão regular em que o grupo 1 é o número. Padrões iniciais: Documento 1 `DECL\s*0*(\d+)`, Documento 2 `\bN\s*[º°o.]?\s*:?\s*0*(\d{3,})`.
- **Região do OCR** (em % da página) e **DPI**, usados no OCR completo.

### Linha de comando (teste, sem janela)

```
MesclarPDF.exe --cli doc1.pdf doc2.pdf saida.pdf [x0,y0,x1,y1]
```

O último argumento é opcional: a região da chave do Documento 2, em % da página. O resultado fica em `saida.pdf` e o status em `saida.pdf.log.txt`. Esse modo usa os padrões iniciais e a ordem crescente.

## Juntar vários PDFs

A aba **Juntar vários PDFs** concatena qualquer quantidade de PDFs, na ordem da lista, sem OCR e sem recompressão (só copia as páginas).

1. Clique em **Adicionar arquivos...** ou **Adicionar pasta...** (a pasta entra em ordem natural: `p2` antes de `p10`).
2. Ajuste a ordem com **Subir**, **Descer** ou **Ordenar por nome**. **Remover** e **Limpar** tiram itens da lista.
3. Confira o arquivo de saída e clique em **Juntar**.

Medido na máquina de teste: 2 PDFs (1.796 páginas, 611 MB) em cerca de 3 s; 300 arquivos de 1 página em cerca de 2,5 s. PDF protegido por senha ou corrompido para o processo e informa o nome do arquivo.

Linha de comando: `MesclarPDF.exe --juntar saida.pdf a.pdf b.pdf c.pdf ...` (status em `saida.pdf.log.txt`).

## Rodar pelo código

Testado com Python 3.11.

```
pip install -r requirements.txt
python mesclar_pdf.py
```

## Gerar o executável (build)

Em Windows, com Python 3.11 e o terminal na pasta do projeto:

```
pip install -r requirements.txt pyinstaller
pyinstaller --noconfirm --onedir --windowed --name MesclarPDF --collect-data rapidocr_onnxruntime mesclar_pdf.py
```

O resultado fica em `dist\MesclarPDF\`. O build leva alguns minutos. Para distribuir, compacte a pasta `dist\MesclarPDF` em um zip.

- Use `--onedir`. Com `--onefile` o programa abre em 20 s a mais de 2 min, porque se extrai por inteiro a cada uso.
- A pasta `MesclarPDF` deve ficar inteira, com a `_internal` ao lado do `.exe`.
- Para reduzir o tamanho, acrescente `--exclude-module` para módulos que o programa não usa (`matplotlib`, `scipy`, `pandas`, `IPython`, `pytest`, `setuptools`, `torch`, `sympy`).

## Limites

- Só Windows. Para outro sistema, rode pelo código ou gere o build nele.
- Uma página por documento em cada PDF.
- A leitura por OCR pode errar um dígito. A conferência de pares pega a maioria desses erros (chave sem par ou repetida).
- O PDF gerado tem aproximadamente o tamanho da soma dos dois de entrada.
