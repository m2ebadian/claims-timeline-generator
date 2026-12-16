import base64
import io
import re
import zipfile
from pathlib import Path

import docx
import pdfplumber

TEXT_TYPES = {".txt", ".csv", ".md", ".json"}
IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


def case_id(name):
    m = re.match(r"(auto|property)[ _-]*claim[ _-]*(\d+)", name.lower())
    return f"{m.group(1)}_claim_{int(m.group(2)):02d}" if m else name


def read_file(name, data):
    ext = Path(name).suffix.lower()
    if ext in TEXT_TYPES:
        return "text", data.decode(errors="replace")
    if ext == ".pdf":
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            return "text", "\n".join(page.extract_text() or "" for page in pdf.pages)
    if ext == ".docx":
        d = docx.Document(io.BytesIO(data))
        lines = [p.text for p in d.paragraphs]
        lines += [" | ".join(c.text for c in row.cells) for t in d.tables for row in t.rows]
        return "text", "\n".join(lines)
    if ext in IMAGE_TYPES:
        return "image", f"data:{IMAGE_TYPES[ext]};base64,{base64.b64encode(data).decode()}"
    return None


def skip(name):
    base = Path(name).name
    return not base or base.startswith(".") or base.lower().startswith("readme") or "__MACOSX" in name


def load_case(path):
    """Returns a list of files: (name, extension, kind, content). kind is 'text' or 'image'."""
    path = Path(path)
    if path.suffix == ".zip":
        z = zipfile.ZipFile(path)
        items = [(n, z.read(n)) for n in z.namelist() if not n.endswith("/") and not skip(n)]
    else:
        items = [(str(f), f.read_bytes()) for f in path.rglob("*") if f.is_file() and not skip(str(f))]
    files = []
    for name, data in sorted(items):
        result = read_file(name, data)
        if result:
            files.append((Path(name).stem, Path(name).suffix.lower()[1:], *result))
    return files
