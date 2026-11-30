"""从 samples 读一个 PDF，分块并打印，验证分块结果。"""
import hashlib
from pathlib import Path

from app.services.parsers import parse_pdf
from app.rag.chunker import chunk_parsed

path = Path("samples/sample.pdf")
parsed = parse_pdf(path, name=path.name)
parsed["filename"] = path.name
doc_key = "samples/sample.pdf"
content_hash = hashlib.sha256(path.read_bytes()).hexdigest()

chunks = chunk_parsed(
    parsed,
    doc_key=doc_key,
    dept_code="D001",
    security_level=1,
    content_hash=content_hash,
)
print(f"总块数: {len(chunks)}")
for c in chunks[:3]:
    print(f"\n[{c.chunk_id}] page={c.page} seq={c.seq} 字数={len(c.text)}")
    print(c.text[:120])

for size in (200, 400, 800):
    cs = chunk_parsed(
        parsed, doc_key=doc_key, dept_code="D001",
        security_level=1, content_hash=content_hash,
        chunk_size=size, overlap=int(size * 0.15),
    )
    avg = sum(len(c.text) for c in cs) / len(cs)
    print(f"chunk_size={size} → 块数={len(cs)}, 平均字数={avg:.0f}")