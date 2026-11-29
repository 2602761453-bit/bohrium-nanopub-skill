"""Core library for the nanopub-assertion-extractor skill.

Design in one sentence: the model only *proposes* assertions; every quote and
every bbox is rebuilt from the PDF character layer here, and anything that
cannot be grounded is downgraded to `unresolved` instead of being guessed.

Public entry points used by the CLI scripts:
    load_case, find_pdf, Document, verify_draft, build_result
"""
import copy
import datetime
import difflib
import glob
import hashlib
import json
import os
import re
import statistics
import sys
import unicodedata

try:
    import pymupdf
except ImportError:                                    # pragma: no cover
    import fitz as pymupdf

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REFERENCES = os.path.join(SKILL_DIR, "references")
VOCAB_PATH = os.path.join(REFERENCES, "controlled-vocabulary.json")
SCHEMA_PATH = os.path.join(REFERENCES, "nanopub-result.schema.json")

SKILL_NAME = "nanopub-assertion-extractor"
SKILL_VERSION = "1.0.0"
SCHEMA_VERSION = "nanopub-result/1.0"

DEFAULT_PARAMS = {
    "min_quote_chars": 20,
    "max_quote_chars": 600,
    "bbox_iou_ok": 0.85,
    "bbox_tolerance_pt": 2.0,
    "strict": False,
}

DASH_MAP = {
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-",
    "\u2014": "-", "\u2212": "-", "\u00ad": None,  # soft hyphen drops out
}
QUOTE_MAP = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"',
}
WS = " \t\r\n\f\v"

NEGATION_RE = re.compile(r"\b(not|no|neither|none|cannot|can't|didn't|doesn't|"
                         r"without|failed to|absence of)\b")
CAUSAL_RE = re.compile(r"\b(caus\w*|due to|because\b|result\w* in|lead\w* to|"
                       r"attributable|effect of|driv\w*)\b")
EFFECT_RE = re.compile(
    r"\b(HR|OR|RR|hazard ratio|odds ratio|risk ratio)\s*[=:]?\s*"
    r"(\d+(?:\.\d+)?)\s*(?:\(\s*95%\s*CI\s*[:=]?\s*(\d+(?:\.\d+)?)\s*[-\u2013]\s*"
    r"(\d+(?:\.\d+)?)\s*\))?", re.IGNORECASE)

COORD_RE = re.compile(r",\s*(?:and|but|whereas|while|yet)\s+|\bwhereas\b|;")
THAT_LIST_RE = re.compile(r"\bthat\b[^.]{0,120},\s*that\b")
HEADING_WORDS = {
    "abstract", "background", "introduction", "methods", "method", "materials and methods",
    "results", "results and discussion", "discussion", "conclusions", "conclusion",
    "conclusion and perspectives", "references", "acknowledgments", "acknowledgements",
    "author contributions", "supporting information", "limitations", "future work",
    "related work", "experimental procedures", "supplementary material", "appendix",
}


# --------------------------------------------------------------------------- #
# text normalisation
# --------------------------------------------------------------------------- #
def _apply(fn, text, m):
    out, outm = [], []
    for i, c in enumerate(text):
        r = fn(c)
        for k in r:
            out.append(k)
            outm.append(m[i])
    return "".join(out), outm


def _dehyphenate_units(text, m):
    """Join 'net-\\nworks' -> 'networks' (typesetter hyphen inside a word)."""
    out, outm = [], []
    i, n = 0, len(text)
    while i < n:
        if text[i] == "-" and i + 1 < n and text[i + 1] in WS:
            j = i + 1
            while j < n and text[j] in WS:
                j += 1
            if (j < n and text[j].isalpha() and "\n" in text[i + 1:j]
                    and out and out[-1].isalpha()):
                i = j
                continue
        out.append(text[i])
        outm.append(m[i])
        i += 1
    return "".join(out), outm


def _join_numeric_ranges(text, m):
    """Join '0.67-\\n0.84' -> '0.67-0.84' (line break after a range dash)."""
    out, outm = [], []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "-" and i + 1 < n and text[i + 1] in WS:
            j = i + 1
            while j < n and text[j] in WS:
                j += 1
            prev = out[-1] if out else ""
            if j < n and text[j].isdigit() and prev.isdigit() and "\n" in text[i + 1:j]:
                out.append("-")
                outm.append(m[i])
                i = j
                continue
        out.append(c)
        outm.append(m[i])
        i += 1
    return "".join(out), outm


def _collapse_ws(text, m):
    out, outm = [], []
    prev_space = False
    for i, c in enumerate(text):
        if c in WS:
            if not prev_space:
                out.append(" ")
                outm.append(m[i])
            prev_space = True
        else:
            out.append(c)
            outm.append(m[i])
            prev_space = False
    return "".join(out), outm


def normalise(text, m, lower=True):
    text, m = _apply(lambda c: unicodedata.normalize("NFKC", c), text, m)
    text, m = _apply(lambda c: DASH_MAP.get(c, c) or "", text, m)
    text, m = _apply(lambda c: QUOTE_MAP.get(c, c), text, m)
    text, m = _dehyphenate_units(text, m)
    text, m = _join_numeric_ranges(text, m)
    text, m = _collapse_ws(text, m)
    if lower:
        text, m = _apply(lambda c: c.lower() if c.isalpha() else c, text, m)
    stripped = text.strip()
    lead = len(text) - len(text.lstrip())
    return stripped, m[lead:lead + len(stripped)]


def norm_text(text):
    return normalise(text, list(range(len(text))))[0]


SENT_SPLIT = re.compile(r"(?<=[.!?])\s+")
ABBREV = {"e.g.", "i.e.", "al.", "vs.", "fig.", "figs.", "no.", "dr.", "approx.",
          "cf.", "etc.", "resp.", "suppl.", "eq.", "ref.", "refs.", "sect.", "sec.",
          "min.", "max.", "ca.", "cf"}


def split_sentences(text):
    cuts = [0]
    for mt in SENT_SPLIT.finditer(text):
        left = text[cuts[-1]:mt.start()].rstrip()
        token = left.split()[-1].lower() if left.split() else ""
        if token in ABBREV or re.fullmatch(r"[a-z]\.", token):
            continue
        cuts.append(mt.end())
    cuts.append(len(text))
    return [(cuts[i], cuts[i + 1]) for i in range(len(cuts) - 1)
            if cuts[i + 1] > cuts[i]]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def iou(a, b):
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = (ax1 - ax0) * (ay1 - ay0)
    area_b = (bx1 - bx0) * (by1 - by0)
    return round(inter / (area_a + area_b - inter), 4)


# --------------------------------------------------------------------------- #
# document model
# --------------------------------------------------------------------------- #
class Paragraph:
    __slots__ = ("pid", "page", "block_ids", "start", "end", "bbox", "text",
                 "raw_text", "read_text", "sentences", "section", "size", "bold")

    def __init__(self, pid, page, block_ids, start, end, bbox, text, raw_text,
                 read_text, sentences, section, size, bold):
        self.pid = pid
        self.page = page
        self.block_ids = block_ids
        self.start = start
        self.end = end
        self.bbox = bbox
        self.text = text
        self.raw_text = raw_text
        self.read_text = read_text
        self.sentences = sentences
        self.section = section
        self.size = size
        self.bold = bold


class PageData:
    __slots__ = ("number", "text", "map", "chars", "rect", "paragraphs", "blocks")

    def __init__(self, number, text, m, chars, rect, paragraphs, blocks):
        self.number = number
        self.text = text
        self.map = m
        self.chars = chars
        self.rect = rect
        self.paragraphs = paragraphs
        self.blocks = blocks

    def paragraph_at(self, offset):
        for p in self.paragraphs:
            if p.start <= offset < p.end:
                return p
        return None


class Document:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.sha256 = sha256_file(self.path)
        self.doc = pymupdf.open(self.path)
        self.pages = []
        self.paragraphs = {}
        self.sentences = {}
        self.meta = {}
        self.body_size = 10.0
        self._build()
        self._assign_sections()
        self.meta = self._extract_meta()

    # -- construction ------------------------------------------------------ #
    def _page_blocks(self, page):
        raw = page.get_text("rawdict")
        blocks = []
        for block in raw["blocks"]:
            if block.get("type") != 0:
                continue
            chars, lines = [], []
            line_counts = []
            size, bold = 0.0, False
            for line in block["lines"]:
                parts = []
                for span in line["spans"]:
                    size = max(size, float(span.get("size", 0)))
                    if int(span.get("flags", 0)) & 16:
                        bold = True
                    for ch in span["chars"]:
                        chars.append((ch["c"], tuple(round(v, 2) for v in ch["bbox"])))
                        parts.append(ch["c"])
                line_counts.append(len(parts))
                lines.append("".join(parts))
            if not chars:
                continue
            bbox = [min(c[1][0] for c in chars), min(c[1][1] for c in chars),
                    max(c[1][2] for c in chars), max(c[1][3] for c in chars)]
            text = "\n".join(lines)
            width = bbox[2] - bbox[0]
            height = bbox[3] - bbox[1]
            if width < page.rect.width * 0.15 and height > 140:
                continue                                  # vertical margin stamp
            if re.match(r"^arxiv:\d{4}\.\d{4,5}", text.strip(), re.IGNORECASE) \
                    and height > 120:
                continue
            blocks.append({
                "block_no": block["number"],
                "chars": chars,
                "lines": lines,
                "line_counts": line_counts,
                "text": text,
                "size": round(size, 2),
                "bold": bold,
                "bbox": bbox,
            })
        blocks.sort(key=lambda b: b["block_no"])
        return blocks

    def _build(self):
        sizes = []
        for pno in range(1, len(self.doc) + 1):
            page = self.doc[pno - 1]
            blocks = self._page_blocks(page)
            chars = []          # (char, bbox, block_no)
            text_parts, origin = [], []
            for b in blocks:
                pos = 0
                for count in b.get("line_counts") or [len(b["chars"])]:
                    for c, bb in b["chars"][pos:pos + count]:
                        chars.append((c, bb, b["block_no"]))
                        text_parts.append(c)
                        origin.append(len(chars) - 1)
                    pos += count
                    text_parts.append("\n")
                    origin.append(None)
                sizes.extend([b["size"]] * max(1, len(b["text"])))
            raw_text = "".join(text_parts)
            text, m = normalise(raw_text, origin)
            blocks_per_char = [chars[i][2] if i is not None else None for i in m]

            runs = []
            by_bno = {}
            for i, bno in enumerate(blocks_per_char):
                if bno is None:
                    continue
                if bno in by_bno:
                    by_bno[bno][1] = i + 1
                else:
                    by_bno[bno] = [i, i + 1]
            for bno in sorted(by_bno, key=lambda k: by_bno[k][0]):
                start, end = by_bno[bno]
                runs.append((start, end, bno))

            by_no = {b["block_no"]: b for b in blocks}
            paragraphs = []
            for start, end, bno in runs:
                if end <= start:
                    continue
                pid = f"P{pno:02d}-B{bno:03d}"
                ptext = text[start:end].strip()
                if not ptext:
                    continue
                lead = text[start:end].find(ptext)
                start2, end2 = start + lead, start + lead + len(ptext)
                boxes = self._boxes(chars, m, start2, end2)
                if not boxes:
                    continue
                pbbox = [min(b[0] for b in boxes), min(b[1] for b in boxes),
                         max(b[2] for b in boxes), max(b[3] for b in boxes)]
                sents = []
                for k, (sa, sb) in enumerate(split_sentences(ptext), start=1):
                    s_boxes = self._boxes(chars, m, start2 + sa, start2 + sb)
                    if not s_boxes:
                        continue
                    sents.append({
                        "sid": f"{pid}-S{k:02d}",
                        "start": start2 + sa,
                        "end": start2 + sb,
                        "bbox": [min(b[0] for b in s_boxes), min(b[1] for b in s_boxes),
                                 max(b[2] for b in s_boxes), max(b[3] for b in s_boxes)],
                        "text": ptext[sa:sb],
                    })
                b = by_no.get(bno, {})
                block_raw = b.get("text", "")
                read_text, _ = normalise(block_raw, list(range(len(block_raw))),
                                         lower=False)
                paragraphs.append(Paragraph(
                    pid=pid, page=pno, block_ids=[bno], start=start2, end=end2,
                    bbox=[round(v, 2) for v in pbbox], text=ptext,
                    raw_text=re.sub(r"\s+", " ", block_raw).strip(),
                    read_text=read_text, sentences=sents, section="front_matter",
                    size=b.get("size", 0.0), bold=b.get("bold", False)))
            pd = PageData(pno, text, m, chars, page.rect, paragraphs, blocks)
            for p in paragraphs:
                self.paragraphs[p.pid] = p
                for s in p.sentences:
                    self.sentences[s["sid"]] = {
                        "sid": s["sid"], "page": pno, "paragraph_id": p.pid,
                        "start": s["start"], "end": s["end"], "bbox": s["bbox"],
                        "text": s["text"], "section": p.section,
                    }
            self.pages.append(pd)
        if sizes:
            self.body_size = round(statistics.median(sizes), 2)

    @staticmethod
    def _boxes(chars, m, start, end):
        boxes = []
        for j in range(start, end):
            ci = m[j]
            if ci is None:
                continue
            ch, bb, _ = chars[ci]
            if ch.strip():
                boxes.append(bb)
        return boxes

    def _assign_sections(self):
        current = "front_matter"
        for page in self.pages:
            for p in page.paragraphs:
                raw = p.raw_text.strip()
                heading = self._is_heading(p, raw)
                if heading:
                    current = re.sub(r"^\d+(\.\d+)*\.?\s*", "", raw).strip()
                    p.section = current
                else:
                    p.section = current
                    for s in p.sentences:
                        self.sentences[s["sid"]]["section"] = current

    def _is_heading(self, p, text):
        if not text or len(text) > 90:
            return False
        low = re.sub(r"[^a-z ]", "", text.lower()).strip()
        if low in HEADING_WORDS:
            return True
        if re.match(r"^\d+(\.\d+)*\.?\s+[A-Z][A-Za-z0-9 ,:/-]{2,80}$", text) and \
                self.body_size and p.size >= self.body_size * 1.02:
            return True
        if (self.body_size and p.size >= self.body_size * 1.2
                and len(text) < 80 and not text.endswith(".")
                and text[0].isupper()):
            return True
        return False

    # -- metadata ---------------------------------------------------------- #
    def _extract_meta(self):
        first = self.pages[0]
        blocks = sorted(first.blocks, key=lambda b: (b["bbox"][1], b["bbox"][0]))
        page_h = first.rect.height
        page_w = first.rect.width
        cands = [b for b in blocks
                 if b["size"] >= max(self.body_size * 1.35, 10.5)
                 and (b["bbox"][3] - b["bbox"][1]) < 170
                 and (b["bbox"][2] - b["bbox"][0]) > page_w * 0.2
                 and b["bbox"][1] < page_h * 0.45]
        max_size = max([b["size"] for b in cands] or [self.body_size])
        title_blocks = [b for b in cands if abs(b["size"] - max_size) < 0.7]
        title_lines = []
        for b in title_blocks[:2]:
            for line in b["text"].split("\n"):
                line = line.strip()
                if not line:
                    continue
                if re.fullmatch(r"(research article|open access|review article|article|"
                                r"original article|brief communication|case report|"
                                r"review|editorial)", line, re.IGNORECASE):
                    continue
                title_lines.append(line)
        title = re.sub(r"\s+", " ", " ".join(title_lines)).strip()

        author_blocks = []
        for b in blocks:
            if any(b is tb for tb in title_blocks):
                continue
            txt = b["text"].strip()
            if not txt or len(txt) > 500:
                continue
            if b["bbox"][1] < (title_blocks[0]["bbox"][3] if title_blocks else 0):
                continue
            if re.match(r"^(abstract|summary|introduction)\b", txt, re.IGNORECASE):
                break
            if (self.body_size * 0.75 <= b["size"] <= max_size * 1.02
                    and b["bbox"][1] < page_h * 0.5):
                author_blocks.append(b)
            if len(author_blocks) >= 5:
                break

        def _names_from(text):
            out = []
            for chunk in re.split(r",|\band\b|\n", text):
                s = re.sub(r"[\d\*\u2020\u2021\u00a7]+", "", chunk).strip()
                s = re.sub(r"\s+", " ", s)
                if not s or len(s) > 70:
                    continue
                if re.search(r"@|https?:|www\.|university|institute|department|"
                             r"research|center|centre|laborator|college|hospital|"
                             r"school|faculty|academy|\{|\}", s, re.IGNORECASE):
                    continue
                if len(s.split()) >= 2 and re.search(r"[A-Za-z\u00c0-\u024f]{2,}", s):
                    out.append(s)
            return out

        authors = []
        for b in author_blocks:
            authors.extend(_names_from(b["text"].replace("\n", ", ")))
        seen, uniq = set(), []
        for a in authors:
            key = a.lower()
            if key not in seen:
                seen.add(key)
                uniq.append(a)

        full = self.doc[0].get_text()
        if len(self.doc) > 1:
            full += "\n" + self.doc[1].get_text()
        year = None
        for pat in (r"published:?\s*[A-Z][a-z]+ \d{1,2},?\s+(\d{4})",
                    r"arXiv:\S+\s*\[[^\]]*\]\s*\d{1,2}\s+[A-Z][a-z]+\s+(\d{4})",
                    r"\u00a9\s*(\d{4})", r"copyright\s*(\d{4})",
                    r"received:?\s*[A-Z][a-z]+ \d{1,2},?\s+(\d{4})"):
            mt = re.search(pat, full, re.IGNORECASE)
            if mt:
                year = int(mt.group(1))
                break
        doi = None
        mt = re.search(r"10\.\d{4,9}/[^\s\]\)>]+", full)
        if mt:
            doi = mt.group(0).rstrip(".,;:)")
            doi = re.sub(r"(?<=\d)(january|february|march|april|may|june|july|"
                         r"august|september|october|november|december)$", "",
                         doi, flags=re.IGNORECASE)
        arxiv_id = None
        mt = re.search(r"arXiv:\s*(\d{4}\.\d{4,5})(?:v\d+)?", full, re.IGNORECASE)
        if mt:
            arxiv_id = mt.group(1)
        venue = ""
        mt = re.search(r"PLOS\s+(ONE|Medicine|Biology|Computational Biology)", full)
        if mt:
            venue = f"PLOS {mt.group(1)}"
        elif re.search(r"plos", full, re.IGNORECASE):
            venue = "PLOS"
        elif re.search(r"arxiv", full, re.IGNORECASE):
            venue = "arXiv preprint"
        return {
            "title": title or "Unknown title",
            "authors": uniq,
            "year": year,
            "venue": venue,
            "doi": doi,
            "arxiv_id": arxiv_id,
            "pdf_path": self.path,
            "pdf_sha256": self.sha256,
            "pdf_pages": len(self.doc),
            "language": "en",
            "metadata_source": "pdf_first_page_heuristic",
        }

    # -- queries ----------------------------------------------------------- #
    def text_chars(self, max_pages=3):
        total = 0
        for page in self.pages[:max_pages]:
            total += sum(1 for c, _, _ in page.chars if c.strip())
        return total

    def max_span_size(self):
        return max([p.size for p in self.paragraphs.values()] or [10.0])

    def locate_quote(self, quote):
        nq = norm_text(quote)
        if not nq:
            return []
        hits = []
        for page in self.pages:
            pos = page.text.find(nq)
            while pos != -1:
                end = pos + len(nq)
                bbox = self._boxes(page.chars, page.map, pos, end)
                if bbox:
                    para = page.paragraph_at(pos)
                    sid = None
                    step = None
                    if para:
                        for s in para.sentences:
                            if s["start"] <= pos < s["end"]:
                                sid = s["sid"]
                                step = s
                                break
                    para_ids = []
                    for p in page.paragraphs:
                        if p.start < end and p.end > pos:
                            para_ids.append(p.pid)
                    hits.append({
                        "page": page.number,
                        "char_start": pos,
                        "char_end": end,
                        "bbox": [min(b[0] for b in bbox), min(b[1] for b in bbox),
                                 max(b[2] for b in bbox), max(b[3] for b in bbox)],
                        "paragraph_id": para.pid if para else None,
                        "paragraph_ids": para_ids,
                        "sentence_id": sid,
                        "sentence": step,
                        "page_size": [round(page.rect.width, 2), round(page.rect.height, 2)],
                        "section": para.section if para else "",
                    })
                pos = page.text.find(nq, pos + 1)
        if not hits:
            relaxed = re.sub(r"-\s*", "", nq)
            if relaxed != nq:
                for page in self.pages:
                    pos = page.text.find(relaxed)
                    if pos != -1:
                        hits.append({
                            "page": page.number, "char_start": pos,
                            "char_end": pos + len(relaxed),
                            "bbox": [min(b[0] for b in self._boxes(page.chars, page.map, pos,
                                                                   pos + len(relaxed))),
                                     min(b[1] for b in self._boxes(page.chars, page.map, pos,
                                                                   pos + len(relaxed))),
                                     max(b[2] for b in self._boxes(page.chars, page.map, pos,
                                                                   pos + len(relaxed))),
                                     max(b[3] for b in self._boxes(page.chars, page.map, pos,
                                                                   pos + len(relaxed)))],
                            "paragraph_id": (page.paragraph_at(pos).pid
                                             if page.paragraph_at(pos) else None),
                            "paragraph_ids": [],
                            "sentence_id": None, "sentence": None,
                            "page_size": [round(page.rect.width, 2),
                                          round(page.rect.height, 2)],
                            "section": "", "relaxed_hyphen": True,
                        })
        return hits

    def sentence(self, sid):
        return self.sentences.get(sid)

    def paragraph(self, pid):
        return self.paragraphs.get(pid)


# --------------------------------------------------------------------------- #
# vocabulary
# --------------------------------------------------------------------------- #
class Vocabulary:
    def __init__(self, path=VOCAB_PATH):
        data = json.load(open(path, encoding="utf-8"))
        self.version = data.get("cv_version", "unknown")
        self.entries = {e["id"]: e for e in data["entries"]}
        self.ids = list(self.entries)
        self.aliases = {}
        for e in data["entries"]:
            for a in e.get("surface_aliases", []):
                key = norm_text(a)
                self.aliases.setdefault(key, set()).add(e["id"])

    def get(self, cid):
        return self.entries.get(cid)

    def alias_map(self, surface):
        cands = self.aliases.get(norm_text(surface or ""), set())
        return next(iter(cands)) if len(cands) == 1 else None

    def suggest(self, cid, n=3):
        return difflib.get_close_matches(cid or "", self.ids, n=n, cutoff=0.45)

    def cue_match(self, cid, text):
        entry = self.entries.get(cid)
        if not entry:
            return False, []
        hits = []
        for pat in entry.get("cue_patterns", []):
            if re.search(pat, text, re.IGNORECASE):
                hits.append(pat)
        return bool(hits), hits

    def type_ok(self, cid, subj_type, obj_type):
        entry = self.entries.get(cid) or {}
        st = entry.get("subject_types") or []
        ot = entry.get("object_types") or []
        return (not st or subj_type in st), (not ot or obj_type in ot)

    def family(self, cid):
        return (self.entries.get(cid) or {}).get("family", "")


# --------------------------------------------------------------------------- #
# draft loading / validation
# --------------------------------------------------------------------------- #
class DraftError(Exception):
    pass


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_case(path):
    if not path:
        for cand in ("/input/case.json", "input/case.json", "case.json"):
            if os.path.exists(cand):
                path = cand
                break
    if not path:
        return None, None
    case = load_json(path)
    case["__path__"] = os.path.abspath(path)
    return case, os.path.abspath(path)


def _resolve(path, base):
    path = os.path.expanduser(str(path))
    if os.path.isabs(path):
        return path
    for root in (base, os.getcwd(), "/input", "/app"):
        cand = os.path.join(root, path)
        if os.path.exists(cand):
            return os.path.abspath(cand)
    return os.path.abspath(os.path.join(base, path))


def find_pdf(case, case_path=None, explicit=None):
    if explicit:
        return _resolve(explicit, os.path.dirname(case_path) if case_path else os.getcwd())
    base = os.path.dirname(case_path) if case_path else os.getcwd()
    if case:
        for key in ("pdf", "pdf_path", "pdfPath", "document", "document_path", "paper_pdf"):
            if isinstance(case.get(key), str) and case[key].lower().endswith(".pdf"):
                return _resolve(case[key], base)
        for key in ("files", "materials", "inputs", "artifacts", "attachments"):
            items = case.get(key)
            if isinstance(items, dict):
                items = list(items.values())
            for it in items or []:
                p = it if isinstance(it, str) else (
                    it.get("path") or it.get("file") or it.get("url") or "")
                if isinstance(p, str) and p.lower().split("?")[0].endswith(".pdf"):
                    cand = _resolve(p, base)
                    if os.path.exists(cand):
                        return cand
    for d in (base, "/input", os.path.join(os.getcwd(), "input"), os.getcwd()):
        if not os.path.isdir(d):
            continue
        found = sorted(glob.glob(os.path.join(d, "**", "*.pdf"), recursive=True))
        if found:
            return os.path.abspath(found[0])
    return None


def load_vocab():
    return Vocabulary(VOCAB_PATH)


# --------------------------------------------------------------------------- #
# paper metadata
# --------------------------------------------------------------------------- #
PAPER_KEYS = ("title", "authors", "year", "venue", "doi", "arxiv_id", "url",
              "pdf_path", "pdf_sha256", "pdf_pages", "language", "license")


def build_paper(doc, case=None, draft=None):
    meta = dict(doc.meta)
    for source in ((draft or {}), (case or {})):
        pm = source.get("paper") if isinstance(source, dict) else None
        if isinstance(pm, dict):
            for k, v in pm.items():
                if v not in (None, "", [], {}):
                    meta[k] = v
    meta["pdf_path"] = doc.path
    meta["pdf_sha256"] = doc.sha256
    meta["pdf_pages"] = len(doc.doc)
    meta.setdefault("language", "en")
    for k in ("title", "authors", "year", "venue", "doi", "arxiv_id", "url", "license"):
        meta.setdefault(k, "" if k != "authors" else [])
    if isinstance(meta.get("authors"), str):
        meta["authors"] = [a.strip() for a in re.split(r";|,", meta["authors"]) if a.strip()]
    meta["authors"] = [str(a) for a in meta.get("authors") or []]
    if isinstance(meta.get("year"), str) and meta["year"].isdigit():
        meta["year"] = int(meta["year"])
    for k in ("title", "venue", "doi", "arxiv_id", "url", "license", "pdf_path"):
        if meta.get(k) is None:
            meta[k] = ""
    if meta.get("language") is None:
        meta["language"] = "en"
    return {k: meta.get(k) for k in PAPER_KEYS}


def source_block(paper, page, section, source_id=None):
    src = {
        "source_id": source_id or ("S-" + re.sub(r"\W+", "-",
                                                 (paper.get("title") or "paper"))[:40]),
        "paper_title": paper.get("title") or "Unknown title",
        "authors": paper.get("authors") or [],
        "year": paper.get("year"),
        "pdf_sha256": paper.get("pdf_sha256"),
        "page": page,
    }
    for k in ("venue", "doi", "arxiv_id", "url"):
        if paper.get(k):
            src[k] = paper[k]
    if section:
        src["section"] = section
    return src




_SCHEMA_REASONS = None
_SCHEMA_ENUMS = None


def load_schema_reasons():
    global _SCHEMA_REASONS
    if _SCHEMA_REASONS is None:
        schema = json.load(open(SCHEMA_PATH, encoding="utf-8"))
        _SCHEMA_REASONS = schema["$defs"]["unresolved"]["properties"]["reason"]["enum"]
    return _SCHEMA_REASONS


def load_schema_enums():
    global _SCHEMA_ENUMS
    if _SCHEMA_ENUMS is None:
        schema = json.load(open(SCHEMA_PATH, encoding="utf-8"))
        _SCHEMA_ENUMS = {
            "entity_type": schema["$defs"]["entity_type"]["enum"],
            "direction": schema["$defs"]["predicate"]["properties"]["direction"]["enum"],
            "claim_strength": schema["$defs"]["predicate"]["properties"]["claim_strength"]["enum"],
            "role": schema["$defs"]["evidence"]["properties"]["role"]["enum"],
            "split_rule": schema["$defs"]["provenance"]["properties"]["split_rule"]["enum"],
        }
    return _SCHEMA_ENUMS


SCHEMA_ENUMS_READY = True

__all__ = [name for name in dir() if not name.startswith("_") and name not in
           ("json", "os", "re", "sys", "unicodedata", "statistics", "hashlib",
            "difflib", "glob", "copy", "datetime", "pymupdf")]
