"""PaddleOCR local, con entorno separado cuando SIGER usa otro Python.

El proceso auxiliar recibe únicamente PNG por stdin y devuelve líneas OCR
por stdout. No usa la red ni escribe imágenes o datos del expediente al disco.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys

MODELOS = ("PP-OCRv5_mobile_det", "latin_PP-OCRv5_mobile_rec")
ROOT = Path(__file__).resolve().parent
VARS = ("PADDLEOCR_TEXT_DETECTION_MODEL_DIR", "PADDLEOCR_TEXT_RECOGNITION_MODEL_DIR")


def model_dirs():
    roots = []
    if os.environ.get("PADDLEOCR_MODEL_ROOT"):
        roots.append(Path(os.environ["PADDLEOCR_MODEL_ROOT"]).expanduser())
    for name in ("PROGRAMDATA", "LOCALAPPDATA"):
        if os.environ.get(name):
            roots.append(Path(os.environ[name]) / "EstadoCuentaEngine" / "PaddleOCR")
    roots += [Path(getattr(sys, "_MEIPASS", ROOT)) / "models" / "paddleocr",
              ROOT.parent / "estado-cuenta-engine" / "models" / "paddleocr",
              ROOT.parent / "estado-cuenta-engine-master" / "models" / "paddleocr",
              Path.home() / ".paddlex" / "official_models"]
    result = []
    for name, var in zip(MODELOS, VARS):
        configured = os.environ.get(var)
        candidates = [Path(configured).expanduser()] if configured else [r/name for r in roots]
        directory = next((p.resolve() for p in candidates if (p/"inference.pdiparams").is_file()
                          and (p/"inference.yml").is_file()
                          and ((p/"inference.json").is_file() or (p/"inference.pdmodel").is_file())), None)
        if directory is None:
            raise ValueError(f"Falta el modelo local {name}. Revisa OCR_CEDULA.md.")
        result.append(directory)
    return tuple(result)


def has_paddle():
    return all(importlib.util.find_spec(p) is not None for p in ("paddle", "paddleocr", "numpy", "PIL"))


def python_candidates():
    """No instalar nada en los entornos existentes. Detectar ECE y OCR dedicado."""
    executable = Path("Scripts/python.exe" if os.name == "nt" else "bin/python")
    paths = [ROOT / ".venv-ocr" / executable]
    paths += [ROOT.parent / name / ".venv" / executable
              for name in ("estado-cuenta-engine-master", "estado-cuenta-engine")]
    return paths


def _run(python, args, *, png=None, timeout=20):
    env = dict(os.environ, PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="1", HF_HUB_OFFLINE="1",
               TRANSFORMERS_OFFLINE="1", HF_DATASETS_OFFLINE="1",
               PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT="0", PYTHONUTF8="1")
    return subprocess.run([str(python), "-I", str(ROOT/"ocr_runtime.py"), *args],
                          input=png, capture_output=True, timeout=timeout, env=env,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def resolve_python():
    """Devuelve None para OCR interno, o el Python compatible reutilizado."""
    configured = os.environ.get("SIGER_OCR_PYTHON")
    candidates = [Path(configured).expanduser()] if configured else python_candidates()
    if not configured and has_paddle():
        return None
    for python in candidates:
        if not python.is_file():
            continue
        try:
            result = _run(python, ["--probe"])
            if result.returncode == 0 and result.stdout.strip() == b"OK":
                return python
        except (OSError, subprocess.TimeoutExpired):
            continue
    raise ValueError("PaddleOCR no está disponible en un Python compatible. Ejecuta PREPARAR_OCR.ps1; SIGER puede reutilizar el entorno de Estado de Cuenta Engine.")


# Archivos de inferencia de los modelos oficiales usados por ECE, verificados
# durante la prueba local. La descarga sólo puede iniciarse desde la instalación.
MODEL_HASHES = {
    "PP-OCRv5_mobile_det": {
        "inference.json": "05feef1acb00aa4cd7362b15f7f501fc4f99d7b1fa73c1c871e0c7b1504b0f5c",
        "inference.yml": "98069072e1b6b37d727fd9d9f11725faa46d6ea0de012f2ed26caea011c37699",
        "inference.pdiparams": "afa1820cb16c1fd0dad589d0f8b389139061c1ef6d68019685fd07be997dda5b",
    },
    "latin_PP-OCRv5_mobile_rec": {
        "inference.json": "820b2ee8e5072de5156c3d55124c2b03c82ef278d59f453f857c0789bacb4da1",
        "inference.yml": "0bbe984570f597af3638e50bdf2e8276f3ab26a61966096538b3b0d1849f5c84",
        "inference.pdiparams": "53cdc8b481a7394bb108f96d0fb3432b0a8f392e22c7d18f06dbb2d42b8b25f9",
    },
}


def preparar_modelos():
    import hashlib
    import tempfile
    from urllib.request import urlopen
    try:
        model_dirs()
        return
    except ValueError:
        pass
    root = Path.home() / ".paddlex" / "official_models"
    for model, files in MODEL_HASHES.items():
        folder = root / model
        folder.mkdir(parents=True, exist_ok=True)
        for filename, digest in files.items():
            destination = folder / filename
            if destination.is_file() and hashlib.sha256(destination.read_bytes()).hexdigest() == digest:
                continue
            print(f"Preparando {model}/{filename}…", flush=True)
            url = f"https://huggingface.co/PaddlePaddle/{model}/resolve/main/{filename}"
            with urlopen(url, timeout=90) as response:
                data = response.read(20*1024*1024+1)
            if len(data) > 20*1024*1024 or hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"No se pudo verificar {model}/{filename}.")
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
                tmp.write(data)
                temporary = Path(tmp.name)
            try:
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)
    model_dirs()


def _read_png(png):
    root_det, root_rec = model_dirs()
    os.environ.update(PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="1", HF_HUB_OFFLINE="1",
                      TRANSFORMERS_OFFLINE="1", HF_DATASETS_OFFLINE="1",
                      PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT="0")
    import numpy as np
    from PIL import Image
    from paddleocr import PaddleOCR
    motor = PaddleOCR(device="cpu", text_detection_model_name=MODELOS[0],
        text_detection_model_dir=str(root_det), text_recognition_model_name=MODELOS[1],
        text_recognition_model_dir=str(root_rec), use_doc_orientation_classify=False,
        use_doc_unwarping=False, use_textline_orientation=False, enable_mkldnn=False,
        cpu_threads=2)
    with Image.open(io.BytesIO(png)) as image:
        img = np.array(image.convert("RGB"))[:, :, ::-1].copy()
    words = []
    for r in motor.predict(img):
        for label, poly, score in zip(r["rec_texts"], r["rec_polys"], r["rec_scores"]):
            if score >= .65 and label.strip():
                xs, ys = zip(*poly)
                words.append((min(xs), min(ys), max(xs), max(ys), label.strip()))
    bands = []
    for box in sorted(words, key=lambda b: (b[1]+b[3])/2):
        mid = (box[1]+box[3])/2
        if bands and abs(mid-bands[-1][0]) < max(8, (box[3]-box[1])*.65):
            bands[-1][1].append(box)
        else:
            bands.append((mid, [box]))
    return "\n".join(" ".join(b[4] for b in sorted(row, key=lambda b:b[0])) for _,row in bands)


def leer_png(png):
    # Comprobar los modelos antes de abrir una imagen privada en otro proceso.
    model_dirs()
    python = resolve_python()
    try:
        if python is None:
            return _read_png(png)
        result = _run(python, ["--image"], png=png, timeout=180)
        if result.returncode == 0:
            payload = json.loads(result.stdout)
            if isinstance(payload.get("text"), str):
                return payload["text"]
    except subprocess.TimeoutExpired as exc:
        raise ValueError("PaddleOCR superó tres minutos en esta página.") from exc
    except Exception as exc:
        raise ValueError("PaddleOCR no pudo leer la página. Revisa la instalación y los modelos locales.") from exc
    raise ValueError("El entorno PaddleOCR auxiliar no pudo leer la página. Ejecuta PREPARAR_OCR.ps1.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        if has_paddle():
            print("OK")
            sys.exit(0)
        sys.exit(1)
    if sys.argv[1:] in (["--check"], ["--runtime-check"]):
        try:
            if sys.argv[1:] == ["--check"]:
                model_dirs()
            python = resolve_python()
            print("PaddleOCR disponible:", python or sys.executable)
            sys.exit(0)
        except ValueError as error:
            print(str(error))
            sys.exit(1)
    if sys.argv[1:] == ["--prepare-models"]:
        try:
            preparar_modelos()
            print("Modelos locales listos.")
            sys.exit(0)
        except Exception:
            print("No se pudieron preparar los modelos oficiales. Revisa la conexión o reutiliza los modelos de ECE.")
            sys.exit(1)
    if sys.argv[1:] == ["--image"]:
        try:
            # Mantener stdout reservado al protocolo, incluso si Paddle imprime.
            with contextlib.redirect_stdout(sys.stderr):
                text = _read_png(sys.stdin.buffer.read())
            print(json.dumps({"text": text}, ensure_ascii=True))
        except Exception:
            # Nunca imprimir datos OCR ni rutas del expediente en el error.
            sys.exit(1)
    else:
        sys.exit(2)
