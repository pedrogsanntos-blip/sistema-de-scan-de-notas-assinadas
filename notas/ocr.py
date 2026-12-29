"""Ponte com o Tesseract, o leitor de texto instalado no PC."""
import csv
import io
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import cv2

TESSDATA = Path(__file__).resolve().parent.parent / "tessdata"


class LeitorAusente(RuntimeError):
    pass


@dataclass
class Palavra:
    texto: str
    x: int
    y: int
    l: int
    a: int
    conf: float

    @property
    def x1(self): return self.x + self.l
    @property
    def y1(self): return self.y + self.a
    @property
    def cy(self): return self.y + self.a / 2


def executavel():
    candidatos = [os.environ.get("NOTAS_TESSERACT"), shutil.which("tesseract"),
                  r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                  os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe")]
    for c in candidatos:
        if c and Path(c).is_file():
            return c
    raise LeitorAusente("O leitor de texto (Tesseract) nao foi encontrado. Rode o INSTALAR.bat de novo.")


def _rodar(img, psm, *extra):
    ok, png = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    # caminho relativo + cwd: evita problema com acentos no caminho do Windows
    r = subprocess.run([executavel(), "stdin", "stdout", "--tessdata-dir", ".", "-l", "por", "--dpi", "300", "--psm", str(psm), *extra],
                       input=png.tobytes(), capture_output=True, cwd=TESSDATA, timeout=120,
                       env={**os.environ, "OMP_THREAD_LIMIT": "1"}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode:
        raise RuntimeError("Falha no leitor de texto: " + r.stderr.decode("utf-8", "replace")[-300:])
    return r.stdout.decode("utf-8", "replace")


def palavras(img, psm=6):
    saida = []
    for d in csv.DictReader(io.StringIO(_rodar(img, psm, "-c", "tessedit_create_tsv=1")), delimiter="\t", quoting=csv.QUOTE_NONE):
        if d.get("level") == "5" and (d.get("text") or "").strip():
            saida.append(Palavra(d["text"].strip(), int(d["left"]), int(d["top"]), int(d["width"]), int(d["height"]), float(d["conf"])))
    return saida


def reler(img, x0, y0, x1, y1, margem=12):
    """Segunda leitura de um pedaco da folha, ampliado."""
    h, w = img.shape
    r = img[max(0, int(y0) - margem):min(h, int(y1) + margem), max(0, int(x0) - margem):min(w, int(x1) + margem)]
    if not r.size:
        return ""
    r = cv2.resize(r, None, fx=1.6, fy=1.6, interpolation=cv2.INTER_CUBIC)
    r = cv2.copyMakeBorder(r, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255)
    return " ".join(_rodar(r, 7).split())
