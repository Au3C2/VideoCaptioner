"""Extract title and actor metadata from Kodi-style NFO files.

NFO files share the stem of their video (or subtitle) file, e.g.
``MIDA-849.mp4`` and ``MIDA-849.nfo``. The metadata is used to give the
translation model names and titles it should keep consistent.
"""

import re
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Union

from videocaptioner.core.utils.logger import setup_logger

logger = setup_logger("nfo_parser")

# Safety limits: NFO metadata is untrusted and is repeated in every LLM batch.
_MAX_NFO_BYTES = 5 * 1024 * 1024
_MAX_TITLE_LEN = 200
_MAX_ACTOR_LEN = 100
_MAX_ACTORS = 20

# Encodings tried in order when an NFO has no explicit XML declaration.
_FALLBACK_ENCODINGS = ("utf-8-sig", "utf-8", "gbk", "gb18030")


def _sanitize(text: str) -> str:
    """Remove invisible control/format characters and angle brackets.

    Stripping angle brackets keeps untrusted NFO text from breaking the
    prompt's XML-like sections (``<terminology_and_requirements>`` etc.).
    Unicode category ``C`` covers C0/C1 controls, zero-width and bidi
    formatting characters that would otherwise slip into the prompt.
    """
    chars: List[str] = []
    for char in text:
        if unicodedata.category(char).startswith("C"):
            chars.append(" ")
        elif char in "<>":
            continue
        else:
            chars.append(char)
    return re.sub(r"\s+", " ", "".join(chars)).strip()


def _load_root(path: Path) -> Optional[ET.Element]:
    """Load an NFO root element, tolerating common encodings and BOMs."""
    try:
        if path.stat().st_size > _MAX_NFO_BYTES:
            logger.warning("NFO file too large, skipping: %s", path)
            return None
        raw = path.read_bytes()
    except OSError as exc:
        logger.warning("Failed to read NFO file %s: %s", path, exc)
        return None

    head = raw[:256].decode("ascii", errors="ignore")
    declared = re.search(r'encoding=["\']([A-Za-z0-9._-]+)["\']', head)

    encodings: List[str] = []
    if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        encodings.append("utf-32")
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings.append("utf-16")
    if declared:
        encodings.append(declared.group(1))
    encodings += _FALLBACK_ENCODINGS

    for encoding in encodings:
        try:
            text = raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
        try:
            return ET.fromstring(text)
        except ET.ParseError:
            continue

    logger.warning("Failed to parse NFO file %s (tried %s)", path, encodings)
    return None


def find_nfo(source_path: Union[str, Path]) -> Optional[Path]:
    """Return the sibling NFO file for a video/subtitle path, if it exists."""
    if not source_path:
        return None
    path = Path(source_path)
    if not path.name:
        return None
    nfo_path = path.with_suffix(".nfo")
    return nfo_path if nfo_path.is_file() else None


def parse_nfo_metadata(nfo_path: Union[str, Path]) -> Dict[str, object]:
    """Parse title and actors from an NFO file.

    Supports both ``<actor><name>X</name></actor>`` and ``<actor>X</actor>``
    layouts. Returns an empty dict when the file cannot be parsed.
    """
    root = _load_root(Path(nfo_path))
    if root is None:
        return {}

    title = _sanitize(root.findtext("title") or "")[:_MAX_TITLE_LEN]

    actors: List[str] = []
    for actor in root.findall("actor")[:_MAX_ACTORS]:
        name = (actor.findtext("name") or "").strip()
        if not name:
            name = (actor.text or "").strip()
        name = _sanitize(name)[:_MAX_ACTOR_LEN]
        if name:
            actors.append(name)

    return {"title": title, "actors": actors}


def build_nfo_context(source_path: Optional[Union[str, Path]]) -> str:
    """Build a prompt fragment describing the video title and actors.

    Returns an empty string when no sibling NFO exists, it cannot be parsed,
    or it yields neither a title nor actors.
    """
    if not source_path:
        return ""

    path = Path(source_path)
    nfo_path = find_nfo(path)
    if nfo_path is None:
        return ""

    metadata = parse_nfo_metadata(nfo_path)
    if not metadata:
        return ""

    title = str(metadata.get("title") or "").strip()
    actors = [str(name) for name in metadata.get("actors", []) if str(name).strip()]
    if not title and not actors:
        return ""
    if not title:
        title = _sanitize(path.stem)[:_MAX_TITLE_LEN]

    parts: List[str] = []
    if title:
        parts.append(f'The video title is "{title}".')
    if actors:
        parts.append("The actors are: " + ", ".join(actors) + ".")
        parts.append("Use these names consistently.")
    return " ".join(parts)
