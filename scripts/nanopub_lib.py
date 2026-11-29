"""Facade for the nanopub-assertion-extractor skill.

Implementation lives in two modules so each stays reviewable:
  nanopub_core   - PDF character index, paragraph/sentence model, vocabulary,
                   source metadata
  nanopub_verify - evidence verification, status/confidence, result assembly
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nanopub_core import (  # noqa: F401
    SKILL_DIR, REFERENCES, VOCAB_PATH, SCHEMA_PATH, SKILL_NAME, SKILL_VERSION,
    SCHEMA_VERSION, DEFAULT_PARAMS, pymupdf, Paragraph, PageData, Document,
    Vocabulary, DraftError, load_json, load_case, find_pdf, load_vocab,
    build_paper, source_block, norm_text, normalise, split_sentences,
    sha256_file, sha256_text, iou, load_schema_reasons, load_schema_enums,
    PAPER_KEYS, NEGATION_RE, CAUSAL_RE, EFFECT_RE, COORD_RE, THAT_LIST_RE,
    HEADING_WORDS,
)
from nanopub_verify import (  # noqa: F401
    AssertionResult, verify_assertion, verify_draft,
)
