"""Mesclar PDF por chave: intercala páginas de dois PDFs pareando pelo número-chave.

Lê PDF com texto (extração direta) e PDF em imagem (OCR). Uma página por documento.
"""
import os
import re
import sys
import queue
import threading
import multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor, as_completed

import pymupdf

PADRAO_DOC1 = r"DECL\s*0*(\d+)"
PADRAO_DOC2 = r"\bN\s*[º°o.]?\s*:?\s*0*(\d{3,})"
REGIAO_OCR = (0, 0, 50, 20)  # % da página: esquerda, topo, direita, base
DPI_OCR = 150
CHUNK = 8

_ocr = None


def _get_ocr(threads=-1):
    global _ocr
    if _ocr is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr = RapidOCR(intra_op_num_threads=threads, inter_op_num_threads=1)
    return _ocr


def _norm(s):
    s = s.strip()
    return (s.lstrip("0") or "0") if s.isdigit() else s.upper()


def _ocr_texto(page, regiao, dpi):
    r = page.rect
    clip = pymupdf.Rect(
        r.x0 + r.width * regiao[0] / 100, r.y0 + r.height * regiao[1] / 100,
        r.x0 + r.width * regiao[2] / 100, r.y0 + r.height * regiao[3] / 100,
    )
    pm = page.get_pixmap(dpi=dpi, clip=clip)
    res, _ = _get_ocr()(pm.tobytes("png"), use_cls=False)
    return " ".join(x[1] for x in (res or []))


def _chave_ocr(page, rx, regiao, dpi):
    for reg in (regiao, (0, 0, 100, 100)):
        m = rx.search(_ocr_texto(page, reg, dpi))
        if m:
            return _norm(m.group(1))
    return None


def _chave_rapida(page, rx, linha):
    """OCR só de reconhecimento numa região marcada (uma linha). ~20x mais rápido que o OCR completo."""
    r = page.rect
    clip = pymupdf.Rect(
        r.x0 + r.width * linha[0] / 100, r.y0 + r.height * linha[1] / 100,
        r.x0 + r.width * linha[2] / 100, r.y0 + r.height * linha[3] / 100,
    )
    pm = page.get_pixmap(dpi=200, clip=clip)
    res, _ = _get_ocr()(pm.tobytes("png"), use_det=False, use_cls=False, use_rec=True)
    m = rx.search(" ".join(x[0] for x in (res or [])))
    return _norm(m.group(1)) if m else None


def _ocr_chunk(path, padrao, regiao, dpi, idxs, threads):
    _get_ocr(threads)
    rx = re.compile(padrao, re.I)
    doc = pymupdf.open(path)
    return [(i, _chave_ocr(doc[i], rx, regiao, dpi)) for i in idxs]


def ler_chaves(path, padrao, regiao, dpi, workers, threads, progresso, cancelar, nome, linha=None):
    """Retorna lista de chaves (uma por página). Texto primeiro; OCR só no que faltar.

    Com `linha` (região marcada, em % da página), tenta antes o OCR rápido; o que falhar cai no OCR completo."""
    rx = re.compile(padrao, re.I)
    doc = pymupdf.open(path)
    n = doc.page_count
    chaves = [None] * n
    pend = []
    for i in range(n):
        if cancelar.is_set():
            raise InterruptedError
        txt = doc[i].get_text()
        m = rx.search(txt) if len(txt.strip()) >= 20 else None
        if m:
            chaves[i] = _norm(m.group(1))
        else:
            pend.append(i)
        if i % 25 == 0:
            progresso(i, n, f"{nome}: lendo texto")
    progresso(n - len(pend), n, f"{nome}: {n - len(pend)} páginas com texto, {len(pend)} para OCR")
    if pend and linha:
        resto, acertos = [], 0
        for c, i in enumerate(pend):
            if cancelar.is_set():
                raise InterruptedError
            k = _chave_rapida(doc[i], rx, linha)
            if k is None:
                resto.append(i)
            else:
                chaves[i], acertos = k, acertos + 1
            if c % 20 == 0:
                progresso(n - len(pend) + c, n, f"{nome}: OCR rápido")
            if c == 19 and acertos == 0:  # região marcada não serve: segue com o OCR completo
                resto += pend[c + 1:]
                break
        pend = resto
        progresso(n - len(pend), n, f"{nome}: OCR rápido leu {n - len(pend)}; {len(pend)} no OCR completo")
    if pend:
        feitas = n - len(pend)
        blocos = [pend[k:k + CHUNK] for k in range(0, len(pend), CHUNK)]
        with ProcessPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(_ocr_chunk, path, padrao, regiao, dpi, b, threads) for b in blocos]
            try:
                for f in as_completed(futs):
                    if cancelar.is_set():
                        raise InterruptedError
                    for i, k in f.result():
                        chaves[i] = k
                    feitas += CHUNK
                    progresso(min(feitas, n), n, f"{nome}: OCR")
            except BaseException:
                for f in futs:
                    f.cancel()
                raise
    return chaves


def mesclar(p1, p2, saida, pad1, pad2, regiao, dpi, decrescente, progresso, cancelar, linha1=None, linha2=None, so_doc1=False):
    """Retorna (ok, mensagem). so_doc1: ignora as páginas do Doc 2 sem par no Doc 1."""
    cpu = os.cpu_count() or 2
    workers = max(1, min(4, cpu // 2))
    threads = max(1, cpu // workers)
    k1 = ler_chaves(p1, pad1, regiao, dpi, workers, threads, progresso, cancelar, "Doc 1", linha1)
    k2 = ler_chaves(p2, pad2, regiao, dpi, workers, threads, progresso, cancelar, "Doc 2", linha2)

    sem1 = [i + 1 for i, k in enumerate(k1) if k is None]
    sem2 = [] if so_doc1 else [i + 1 for i, k in enumerate(k2) if k is None]
    if sem1 or sem2:
        return False, (f"Chave não encontrada.\nDoc 1, páginas: {sem1[:20]}\nDoc 2, páginas: {sem2[:20]}\n"
                       "Ajuste o padrão ou a região do OCR em 'Opções avançadas'.")
    dup1 = {k for k in k1 if k1.count(k) > 1} if len(set(k1)) != len(k1) else set()
    dup2 = {k for k in k2 if k2.count(k) > 1} if len(set(k2)) != len(k2) else set()
    if so_doc1:
        dup2 &= set(k1)  # repetição só importa se a chave está no Doc 1
    if dup1 or dup2:
        return False, f"Chaves repetidas.\nDoc 1: {sorted(dup1)[:20]}\nDoc 2: {sorted(dup2)[:20]}"
    m2 = {k: i for i, k in enumerate(k2) if k is not None}
    s1 = [k for k in k1 if k not in m2]
    s2 = [] if so_doc1 else sorted(set(k2) - set(k1))
    if s1 or s2:
        return False, (f"Sem par.\nDoc 1 sem Doc 2: {s1[:20]} (total {len(s1)})\n"
                       f"Doc 2 sem Doc 1: {s2[:20]} (total {len(s2)})")

    def ordem(i):
        k = k1[i]
        return (0, int(k)) if k.isdigit() else (1, k)
    ordem_pag = sorted(range(len(k1)), key=ordem, reverse=decrescente)

    # Copia cada PDF inteiro uma vez e reordena com select(): bem mais rápido e sem duplicar recursos.
    d1, d2 = pymupdf.open(p1), pymupdf.open(p2)
    total = len(ordem_pag)
    out = pymupdf.open()
    progresso(0, 3, "Copiando documento 1")
    out.insert_pdf(d1)
    if cancelar.is_set():
        raise InterruptedError
    progresso(1, 3, "Copiando documento 2")
    out.insert_pdf(d2)
    if cancelar.is_set():
        raise InterruptedError
    n1 = d1.page_count
    seq = []
    for i in ordem_pag:
        seq += [i, n1 + m2[k1[i]]]
    out.select(seq)
    progresso(2, 3, "Salvando (pode demorar)")
    out.save(saida, garbage=1, deflate=False)
    progresso(3, 3, "Concluído")
    ign = f" {d2.page_count - total} páginas do Doc 2 ignoradas." if so_doc1 and d2.page_count > total else ""
    return True, f"Pronto: {total} pares, {out.page_count} páginas.{ign}\n{saida}"


def juntar(arquivos, saida, progresso, cancelar):
    """Junta vários PDFs, na ordem dada, em um só. Sem OCR e sem recompressão: só copia os objetos."""
    n = len(arquivos)
    out = pymupdf.open()
    for i, p in enumerate(arquivos):
        if cancelar.is_set():
            raise InterruptedError
        progresso(i, n + 1, f"Lendo {os.path.basename(p)}")
        try:
            with pymupdf.open(p) as d:
                if d.needs_pass:
                    return False, f"Arquivo protegido por senha: {p}"
                out.insert_pdf(d)
        except Exception as e:
            return False, f"Não foi possível ler {p}: {e}"
    progresso(n, n + 1, "Salvando (pode demorar)")
    out.save(saida, garbage=0, deflate=False)
    progresso(n + 1, n + 1, "Concluído")
    return True, f"Pronto: {n} arquivos, {out.page_count} páginas.\n{saida}"


# ----------------------------- interface -----------------------------

def interface():
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    root = tk.Tk()
    root.title("Mesclar PDF")
    try:  # ícone da janela (no exe, o arquivo vai junto via --add-data)
        root.iconbitmap(os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "icone.ico"))
    except Exception:
        pass
    root.geometry("760x640")
    q = queue.Queue()
    cancelar = threading.Event()

    pasta = tk.StringVar()
    doc1 = tk.StringVar()
    doc2 = tk.StringVar()
    ordem = tk.StringVar(value="Crescente")
    so_doc1 = tk.BooleanVar(value=False)
    saida = tk.StringVar()
    pad1 = tk.StringVar(value=PADRAO_DOC1)
    pad2 = tk.StringVar(value=PADRAO_DOC2)
    reg = [tk.StringVar(value=str(v)) for v in REGIAO_OCR]
    dpi = tk.StringVar(value=str(DPI_OCR))

    nb = ttk.Notebook(root)
    nb.pack(fill="x", padx=5, pady=5)
    f = ttk.Frame(nb, padding=10)
    f2 = ttk.Frame(nb, padding=10)
    nb.add(f, text="Intercalar por chave")
    nb.add(f2, text="Juntar vários PDFs")
    f.columnconfigure(1, weight=1)
    bx = ttk.Frame(root, padding=(10, 0, 10, 10))  # progresso e log, comuns às duas abas
    bx.pack(fill="both", expand=True)
    bx.columnconfigure(0, weight=1)
    bx.rowconfigure(2, weight=1)

    ttk.Label(f, text="Pasta com os PDFs:").grid(row=0, column=0, sticky="w", pady=3)
    ttk.Entry(f, textvariable=pasta).grid(row=0, column=1, sticky="ew", padx=5)
    ttk.Button(f, text="Procurar...", command=lambda: escolher_pasta()).grid(row=0, column=2)

    ttk.Label(f, text="Documento 1 (vem primeiro):").grid(row=1, column=0, sticky="w", pady=3)
    cb1 = ttk.Combobox(f, textvariable=doc1, state="readonly")
    cb1.grid(row=1, column=1, sticky="ew", padx=5)
    ttk.Label(f, text="Documento 2 (vem em segundo):").grid(row=2, column=0, sticky="w", pady=3)
    cb2 = ttk.Combobox(f, textvariable=doc2, state="readonly")
    cb2.grid(row=2, column=1, sticky="ew", padx=5)
    txt_m = {1: tk.StringVar(value="Marcar chave (OCR rápido)"), 2: tk.StringVar(value="Marcar chave (OCR rápido)")}
    ttk.Button(f, textvariable=txt_m[1], command=lambda: marcar(1)).grid(row=1, column=2, sticky="ew")
    ttk.Button(f, textvariable=txt_m[2], command=lambda: marcar(2)).grid(row=2, column=2, sticky="ew")

    ttk.Label(f, text="Ordem (pela chave do Doc 1):").grid(row=3, column=0, sticky="w", pady=3)
    fo = ttk.Frame(f)
    fo.grid(row=3, column=1, sticky="w", padx=5)
    ttk.Combobox(fo, textvariable=ordem, values=["Crescente", "Decrescente"], state="readonly",
                 width=14).pack(side="left")
    ttk.Checkbutton(fo, text="Só as páginas do Doc 1 (ignorar sobras do Doc 2)", variable=so_doc1
                    ).pack(side="left", padx=10)

    ttk.Label(f, text="Arquivo de saída:").grid(row=4, column=0, sticky="w", pady=3)
    ttk.Entry(f, textvariable=saida).grid(row=4, column=1, sticky="ew", padx=5)
    ttk.Button(f, text="Salvar como...", command=lambda: escolher_saida()).grid(row=4, column=2)

    avc = ttk.Frame(f)
    avc.grid(row=5, column=0, columnspan=3, sticky="ew", pady=4)
    avc.columnconfigure(0, weight=1)
    av = ttk.LabelFrame(avc, text="Chave de pareamento e OCR", padding=6)
    av.columnconfigure(1, weight=1)

    aberto = [False]

    def alternar_avancado():
        aberto[0] = not aberto[0]
        if aberto[0]:
            av.grid(row=1, column=0, sticky="ew", pady=4)
            b_av.config(text="▼ Opções avançadas")
        else:
            av.grid_remove()
            b_av.config(text="▶ Opções avançadas")

    b_av = ttk.Button(avc, text="▶ Opções avançadas", command=alternar_avancado)
    b_av.grid(row=0, column=0, sticky="w")
    ttk.Label(av, text="Padrão da chave no Doc 1 (regex, grupo 1):").grid(row=0, column=0, sticky="w")
    ttk.Entry(av, textvariable=pad1).grid(row=0, column=1, sticky="ew", padx=5)
    ttk.Label(av, text="Padrão da chave no Doc 2 (regex, grupo 1):").grid(row=1, column=0, sticky="w")
    ttk.Entry(av, textvariable=pad2).grid(row=1, column=1, sticky="ew", padx=5)
    r = ttk.Frame(av)
    r.grid(row=2, column=0, columnspan=2, sticky="w", pady=3)
    ttk.Label(r, text="Região do OCR (% da página)  esq:").pack(side="left")
    for lbl, v in zip(("", " topo:", " dir:", " base:"), reg):
        if lbl:
            ttk.Label(r, text=lbl).pack(side="left")
        ttk.Entry(r, textvariable=v, width=4).pack(side="left")
    ttk.Label(r, text="   DPI:").pack(side="left")
    ttk.Entry(r, textvariable=dpi, width=5).pack(side="left")

    bt = ttk.Frame(f)
    bt.grid(row=6, column=0, columnspan=3, pady=6)
    b_exec = ttk.Button(bt, text="Executar", command=lambda: executar())
    b_exec.pack(side="left", padx=5)

    barra = ttk.Progressbar(bx, mode="determinate")
    barra.grid(row=0, column=0, sticky="ew")
    b_canc = ttk.Button(bx, text="Cancelar", state="disabled", command=lambda: cancelar.set())
    b_canc.grid(row=0, column=1, padx=(8, 0))
    status = ttk.Label(bx, text="Aguardando.")
    status.grid(row=1, column=0, columnspan=2, sticky="w", pady=3)
    log = tk.Text(bx, height=8, state="disabled")
    log.grid(row=2, column=0, columnspan=2, sticky="nsew")

    # ---- aba 2: juntar vários PDFs ----
    arqs = []
    saida2 = tk.StringVar()
    f2.columnconfigure(0, weight=1)
    lb = tk.Listbox(f2, selectmode="extended", height=9)
    lb.grid(row=0, column=0, sticky="nsew")
    sb = ttk.Scrollbar(f2, command=lb.yview)
    sb.grid(row=0, column=1, sticky="ns")
    lb.config(yscrollcommand=sb.set)
    bl = ttk.Frame(f2)
    bl.grid(row=0, column=2, sticky="n", padx=5)
    n2 = ttk.Label(f2, text="0 arquivo(s)")
    n2.grid(row=1, column=0, sticky="w")
    ttk.Label(f2, text="Arquivo de saída:").grid(row=2, column=0, sticky="w", pady=(6, 0))
    ttk.Entry(f2, textvariable=saida2).grid(row=3, column=0, columnspan=2, sticky="ew")
    ttk.Button(f2, text="Salvar como...", command=lambda: escolher_saida2()).grid(row=3, column=2, padx=5)
    b_exec2 = ttk.Button(f2, text="Juntar", command=lambda: executar2())
    b_exec2.grid(row=4, column=0, columnspan=3, pady=8)

    def escrever(msg):
        log.config(state="normal")
        log.insert("end", msg + "\n")
        log.see("end")
        log.config(state="disabled")

    def atualizar_saida(*_):
        if pasta.get() and doc1.get() and doc2.get():
            a, b = os.path.splitext(doc1.get())[0], os.path.splitext(doc2.get())[0]
            saida.set(os.path.join(pasta.get(), f"{a} + {b}.pdf"))

    def escolher_pasta():
        d = filedialog.askdirectory(title="Pasta com os PDFs")
        if not d:
            return
        pasta.set(os.path.normpath(d))
        pdfs = sorted(x for x in os.listdir(d) if x.lower().endswith(".pdf"))
        cb1["values"] = pdfs
        cb2["values"] = pdfs
        doc1.set(pdfs[0] if pdfs else "")
        doc2.set(pdfs[1] if len(pdfs) > 1 else "")
        atualizar_saida()

    def escolher_saida():
        s = filedialog.asksaveasfilename(defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
                                         initialfile=os.path.basename(saida.get()))
        if s:
            saida.set(os.path.normpath(s))

    linhas = {1: None, 2: None}

    def limpar_marca(qual):
        linhas[qual] = None
        txt_m[qual].set("Marcar chave (OCR rápido)")

    doc1.trace_add("write", atualizar_saida)
    doc2.trace_add("write", atualizar_saida)
    doc1.trace_add("write", lambda *_: limpar_marca(1))
    doc2.trace_add("write", lambda *_: limpar_marca(2))

    def marcar(qual):
        """Mostra a 1ª página do documento; o usuário arrasta um retângulo em volta do número-chave."""
        import base64
        nome = (doc1 if qual == 1 else doc2).get()
        if not pasta.get() or not nome:
            messagebox.showwarning("Marcar chave", "Escolha a pasta e o documento antes.")
            return
        try:
            pg = pymupdf.open(os.path.join(pasta.get(), nome))[0]
            pm = pg.get_pixmap(dpi=max(20, int(720 / (pg.rect.height / 72))))
            png = base64.b64encode(pm.tobytes("png"))
        except Exception as e:
            messagebox.showwarning("Marcar chave", f"Não foi possível abrir a página: {e}")
            return
        w = tk.Toplevel(root)
        w.title(f"Marcar a chave - {nome}")
        w.transient(root)
        ttk.Label(w, text="Arraste um retângulo bem justo em volta do número-chave (só essa linha) e clique em Confirmar."
                  ).pack(padx=8, pady=4)
        img = tk.PhotoImage(data=png)
        cv = tk.Canvas(w, width=pm.width, height=pm.height, cursor="cross")
        cv.pack(padx=8)
        cv.create_image(0, 0, anchor="nw", image=img)
        cv.image = img
        est = {"ini": None, "ret": None, "caixa": None}

        def press(e):
            est["ini"] = (e.x, e.y)
            if est["ret"]:
                cv.delete(est["ret"])
            est["ret"] = cv.create_rectangle(e.x, e.y, e.x, e.y, outline="red", width=2)

        def drag(e):
            if est["ini"]:
                cv.coords(est["ret"], est["ini"][0], est["ini"][1], e.x, e.y)

        def release(e):
            if est["ini"]:
                x0, x1 = sorted((est["ini"][0], e.x))
                y0, y1 = sorted((est["ini"][1], e.y))
                if x1 - x0 > 4 and y1 - y0 > 3:
                    est["caixa"] = (x0, y0, x1, y1)

        def confirmar():
            if not est["caixa"]:
                messagebox.showwarning("Marcar chave", "Arraste um retângulo sobre o número primeiro.", parent=w)
                return
            x0, y0, x1, y1 = est["caixa"]
            W, H = pm.width, pm.height
            # pequena folga: 1% na largura e 0,25% na altura
            linhas[qual] = (max(0, x0 / W * 100 - 1), max(0, y0 / H * 100 - 0.25),
                            min(100, x1 / W * 100 + 1), min(100, y1 / H * 100 + 0.25))
            txt_m[qual].set("Chave marcada ✓ (OCR rápido)")
            w.destroy()

        cv.bind("<ButtonPress-1>", press)
        cv.bind("<B1-Motion>", drag)
        cv.bind("<ButtonRelease-1>", release)
        bw = ttk.Frame(w)
        bw.pack(pady=6)
        ttk.Button(bw, text="Confirmar", command=confirmar).pack(side="left", padx=5)
        ttk.Button(bw, text="Cancelar", command=w.destroy).pack(side="left", padx=5)
        w.grab_set()

    def natural(s):
        return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]

    def mostrar(sel=()):
        lb.delete(0, "end")
        for p in arqs:
            lb.insert("end", p)
        for i in sel:
            lb.selection_set(i)
        n2.config(text=f"{len(arqs)} arquivo(s)")
        if arqs and not saida2.get():
            saida2.set(os.path.join(os.path.dirname(arqs[0]), "PDFs unidos.pdf"))

    def adicionar(novos):
        for p in novos:
            p = os.path.normpath(p)
            if p not in arqs and p != os.path.normpath(saida2.get() or "?"):
                arqs.append(p)
        mostrar()

    def add_arquivos():
        adicionar(filedialog.askopenfilenames(title="Escolha os PDFs", filetypes=[("PDF", "*.pdf")]))

    def add_pasta():
        d = filedialog.askdirectory(title="Pasta com os PDFs")
        if d:
            adicionar(os.path.join(d, x) for x in sorted(os.listdir(d), key=natural) if x.lower().endswith(".pdf"))

    def remover():
        for i in reversed(lb.curselection()):
            del arqs[i]
        mostrar()

    def mover(d):
        sel = list(lb.curselection())
        if not sel or (d < 0 and sel[0] == 0) or (d > 0 and sel[-1] == len(arqs) - 1):
            return
        for i in (sel if d < 0 else reversed(sel)):
            arqs[i + d], arqs[i] = arqs[i], arqs[i + d]
        mostrar([i + d for i in sel])

    def ordenar():
        arqs.sort(key=lambda p: natural(os.path.basename(p)))
        mostrar()

    def limpar():
        arqs.clear()
        mostrar()

    for t, c in (("Adicionar arquivos...", add_arquivos), ("Adicionar pasta...", add_pasta), ("Subir", lambda: mover(-1)),
                 ("Descer", lambda: mover(1)), ("Ordenar por nome", ordenar), ("Remover", remover), ("Limpar", limpar)):
        ttk.Button(bl, text=t, command=c).pack(fill="x", pady=1)

    def escolher_saida2():
        s = filedialog.asksaveasfilename(defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
                                         initialfile=os.path.basename(saida2.get()) or "PDFs unidos.pdf")
        if s:
            saida2.set(os.path.normpath(s))

    def executar2():
        if len(arqs) < 2:
            messagebox.showwarning("Faltam arquivos", "Adicione pelo menos 2 PDFs.")
            return
        out = saida2.get().strip()
        if not out:
            messagebox.showwarning("Saída", "Informe o arquivo de saída.")
            return
        if os.path.normpath(out) in arqs:
            messagebox.showwarning("Saída", "O arquivo de saída não pode ser um dos arquivos de entrada.")
            return
        try:
            t = os.path.join(os.path.dirname(out) or ".", ".teste_escrita.tmp")
            open(t, "w").close()
            os.remove(t)
        except OSError:
            messagebox.showinfo("Sem permissão", "Sem permissão de escrita nessa pasta. Escolha outro local para salvar.")
            escolher_saida2()
            out = saida2.get().strip()
            if not out:
                return
        if os.path.exists(out) and not messagebox.askyesno("Substituir?", f"{out}\njá existe. Substituir?"):
            return
        cancelar.clear()
        b_exec.config(state="disabled")
        b_exec2.config(state="disabled")
        b_canc.config(state="normal")
        barra["value"] = 0
        escrever(f"Juntando {len(arqs)} arquivos...")
        threading.Thread(target=trabalho, args=((list(arqs), out), {}, juntar), daemon=True).start()

    def progresso(i, n, msg):
        q.put(("p", i, n, msg))

    def trabalho(args, kw, fn=mesclar):
        try:
            ok, msg = fn(*args, progresso, cancelar, **kw)
            q.put(("fim", ok, msg))
        except InterruptedError:
            q.put(("fim", False, "Cancelado."))
        except Exception as e:  # mostra qualquer falha ao usuário
            q.put(("fim", False, f"Erro: {type(e).__name__}: {e}"))

    def executar():
        d1, d2 = doc1.get(), doc2.get()
        if not pasta.get() or not d1 or not d2:
            messagebox.showwarning("Faltam dados", "Escolha a pasta e os dois documentos.")
            return
        if d1 == d2:
            messagebox.showwarning("Documentos iguais", "Documento 1 e Documento 2 precisam ser diferentes.")
            return
        try:
            re.compile(pad1.get())
            re.compile(pad2.get())
            regiao = tuple(float(v.get().replace(",", ".")) for v in reg)
            d = int(dpi.get())
            assert 0 <= regiao[0] < regiao[2] <= 100 and 0 <= regiao[1] < regiao[3] <= 100 and 50 <= d <= 600
        except Exception:
            messagebox.showwarning("Opções avançadas inválidas", "Revise os padrões (regex), a região (0 a 100) e o DPI (50 a 600).")
            return
        out = saida.get().strip()
        if not out:
            messagebox.showwarning("Saída", "Informe o arquivo de saída.")
            return
        # a pasta de saída precisa aceitar escrita
        try:
            t = os.path.join(os.path.dirname(out) or ".", ".teste_escrita.tmp")
            open(t, "w").close()
            os.remove(t)
        except OSError:
            messagebox.showinfo("Sem permissão", "Sem permissão de escrita nessa pasta. Escolha outro local para salvar.")
            escolher_saida()
            out = saida.get().strip()
            if not out:
                return
        if os.path.abspath(out) in (os.path.abspath(os.path.join(pasta.get(), d1)), os.path.abspath(os.path.join(pasta.get(), d2))):
            messagebox.showwarning("Saída", "O arquivo de saída não pode ser um dos documentos de entrada.")
            return
        if os.path.exists(out) and not messagebox.askyesno("Substituir?", f"{out}\njá existe. Substituir?"):
            return
        cancelar.clear()
        b_exec.config(state="disabled")
        b_exec2.config(state="disabled")
        b_canc.config(state="normal")
        barra["value"] = 0
        escrever("Iniciando...")
        args = (os.path.join(pasta.get(), d1), os.path.join(pasta.get(), d2), out, pad1.get(), pad2.get(),
                regiao, d, ordem.get() == "Decrescente")
        kw = {"linha1": linhas[1], "linha2": linhas[2], "so_doc1": so_doc1.get()}
        threading.Thread(target=trabalho, args=(args, kw), daemon=True).start()

    def checar():
        try:
            while True:
                m = q.get_nowait()
                if m[0] == "p":
                    _, i, n, msg = m
                    barra["maximum"] = max(n, 1)
                    barra["value"] = i
                    status.config(text=f"{msg}  ({i}/{n})")
                else:
                    _, ok, msg = m
                    b_exec.config(state="normal")
                    b_exec2.config(state="normal")
                    b_canc.config(state="disabled")
                    status.config(text="Concluído." if ok else "Parado.")
                    escrever(msg)
                    (messagebox.showinfo if ok else messagebox.showwarning)("Mesclar PDF", msg)
        except queue.Empty:
            pass
        root.after(150, checar)

    checar()
    root.mainloop()


if __name__ == "__main__":
    mp.freeze_support()
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    if len(sys.argv) >= 5 and sys.argv[1] == "--juntar":  # --juntar saida a.pdf b.pdf ...
        t0 = __import__("time").time()
        ok, msg = juntar(sys.argv[3:], sys.argv[2], lambda *a: None, threading.Event())
        with open(sys.argv[2] + ".log.txt", "w", encoding="utf-8") as lf:
            lf.write(f"{ok}\n{msg}\ntempo {__import__('time').time() - t0:.1f}s\n")
        sys.exit(0 if ok else 1)
    if len(sys.argv) in (5, 6) and sys.argv[1] == "--cli":  # --cli doc1 doc2 saida [x0,y0,x1,y1 da chave do doc2, em %]
        l2 = tuple(float(v) for v in sys.argv[5].split(",")) if len(sys.argv) == 6 else None
        t0 = __import__("time").time()
        ok, msg = mesclar(sys.argv[2], sys.argv[3], sys.argv[4], PADRAO_DOC1, PADRAO_DOC2, REGIAO_OCR,
                          DPI_OCR, False, lambda *a: None, threading.Event(), linha2=l2)
        with open(sys.argv[4] + ".log.txt", "w", encoding="utf-8") as lf:
            lf.write(f"{ok}\n{msg}\ntempo {__import__('time').time() - t0:.1f}s\n")
        sys.exit(0 if ok else 1)
    interface()
