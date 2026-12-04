"""Catalog extraction, validation and compilation used by CLI and release checks."""
from __future__ import annotations

import re
from pathlib import Path

from babel.messages.catalog import Catalog
from babel.messages.extract import DEFAULT_KEYWORDS, extract_from_dir
from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po, write_po

from loomind_bench.i18n import LOCALES_DIR, SUPPORTED

KEYWORDS = {**DEFAULT_KEYWORDS, "N_": None, "t": None, "tr": None}


def extract_catalog():
    catalog = Catalog(project="Loomind", version="2.0.0")
    root = Path(__file__).parent
    for filename, lineno, message, comments, context in extract_from_dir(
        str(root), method_map=[("**.py", "python"), ("templates/**.html", "jinja2")],
        options_map={"templates/**.html": {"extensions": "jinja2.ext.i18n", "encoding": "utf-8"}},
        keywords=KEYWORDS,
    ):
        catalog.add(message, locations=[(filename, lineno)], auto_comments=comments, context=context)
    return catalog


def check_catalogs() -> list[str]:
    source = extract_catalog()
    errors = []
    pattern = re.compile(r"%\(([^)]+)\)[#0+ .\-]*\d*(?:\.\d+)?[sdf]")
    for locale in SUPPORTED.values():
        path = LOCALES_DIR / locale / "LC_MESSAGES" / "messages.po"
        if not path.exists():
            errors.append("Missing catalog: " + locale)
            continue
        with path.open("rb") as handle:
            catalog = read_po(handle, locale=locale)
        for message in source:
            if not message.id:
                continue
            translated = catalog.get(message.id, context=message.context)
            if translated is None or translated.fuzzy:
                errors.append("%s: missing or fuzzy %r" % (locale, message.id))
                continue
            variants = translated.string if isinstance(translated.string, (list, tuple)) else (translated.string,)
            if len(variants) != (catalog.num_plurals if isinstance(message.id, tuple) else 1):
                errors.append("%s: invalid plural forms %r" % (locale, message.id))
            template = message.id[0] if isinstance(message.id, tuple) else message.id
            for value in variants:
                if not value or set(pattern.findall(template)) != set(pattern.findall(value)):
                    errors.append("%s: missing text or placeholder mismatch %r" % (locale, message.id))
        for message, failures in catalog.check():
            errors.extend("%s: %r: %s" % (locale, message.id, failure) for failure in failures)
    return errors


def run_catalog_command(action: str) -> int:
    if action == "extract":
        LOCALES_DIR.mkdir(exist_ok=True)
        with (LOCALES_DIR / "messages.pot").open("wb") as handle:
            write_po(handle, extract_catalog(), width=100)
        print("Extracted core messages into loomind/locales/messages.pot")
        return 0
    errors = check_catalogs()
    if errors:
        print("\n".join(errors))
        return 1
    if action == "compile":
        for locale in SUPPORTED.values():
            directory = LOCALES_DIR / locale / "LC_MESSAGES"
            with (directory / "messages.po").open("rb") as handle:
                catalog = read_po(handle, locale=locale)
            with (directory / "messages.mo").open("wb") as handle:
                write_mo(handle, catalog)
    print("Translation catalogs %s successfully" % ("compiled" if action == "compile" else "validated"))
    return 0
