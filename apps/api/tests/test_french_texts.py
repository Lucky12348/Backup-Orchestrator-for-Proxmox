"""Phase 8.3.2: the French texts the API writes itself have their accents."""

import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
# Spellings that are always a mistake in French and are not English words.
NO_ACCENT = re.compile(
    r"\b(donnees?|echecs?|echoue\w*|detecte[es]*|termine[es]{1,2}|deja|apres|reseau|etat|hote|numero|verrouille[es]*|"
    r"verifi(?:e|ez|er)|selection(?:nez|ner|ne)|supporte|cree|dedie[es]*|planifie[es]*|precedente?s?|"
    r"demarre[es]*|reessay\w*|ejecter?|connecte[es]*|enregistre[es]*|suite a|mode de selection)\b",
    re.IGNORECASE,
)


def test_french_texts_have_their_accents():
    assert NO_ACCENT.search("Synchronisation terminee")
    faulty = []
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and NO_ACCENT.search(node.value):
                faulty.append(f"{path.name}:{node.lineno} {node.value[:80]}")
    assert faulty == []
