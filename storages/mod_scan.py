# -*- coding: utf-8 -*-

"""Scan a mod folder and count how much of each package is translated. Only reads files.

Status rules and the pairing of separate translation packages are adapted from
utils/mod_scan.py in Rahl81/lingo (MIT).
"""

import os
import re
import unicodedata
from dataclasses import dataclass
from typing import Tuple

from packer.dbpf import DbpfPackage
from packer.stbl import Stbl
from utils.task_runner import CancellationToken, CancelledTask, TaskReporter

STATUS_UNTRANSLATED = 'untranslated'
STATUS_PARTIAL = 'partial'
STATUS_COMPLETE = 'complete'
STATUS_NO_TEXT = 'no_text'
STATUS_UNREADABLE = 'unreadable'
STATUSES = (STATUS_UNTRANSLATED, STATUS_PARTIAL, STATUS_COMPLETE, STATUS_NO_TEXT, STATUS_UNREADABLE)

# Per package, over the tables the scan reads. The whole game has about 170,000 strings per
# language; index entries sharing one table can claim far more from a tiny file.
MAX_TABLE_BYTES = 64 * 1024 * 1024
MAX_STRINGS = 500_000

# Tokens and tags are removed before looking for letters.
_NOT_TEXT = re.compile(r'\{[^{}]*\}|</?[a-zA-Z][^>]*>|&[a-zA-Z]+;|&#\d+;|\\n')
_LETTER = re.compile(r'[^\W\d_]')


@dataclass(frozen=True)
class ModScanRequest:
    folder: str
    source_locale: str
    destination_locale: str


@dataclass(frozen=True)
class ModScanRow:
    path: str
    name: str  # relative to the scanned folder
    status: str
    strings: int = 0
    translated: int = 0
    translations: Tuple[str, ...] = ()  # other packages that supplied translations
    translation_file: bool = False
    error: str = ''


def has_letters(text: str) -> bool:
    """False for tokens, numbers and one-word acronyms: they stay the same in every language."""
    clean = _NOT_TEXT.sub('', text).strip()
    if not _LETTER.search(clean):
        return False
    return not (len(clean.split()) == 1 and clean.isupper())


def find_packages(folder: str, token: CancellationToken, on_error=None) -> list:
    """All .package files below the folder. Linked folders are followed once, loops are not."""
    try:
        os.listdir(folder)  # os.walk hides the error for a missing or locked top folder
    except OSError as e:  # the default text doubles every backslash in the path
        raise OSError(f'{e.strerror}: {folder}') from e
    top = os.path.normcase(os.path.realpath(folder))
    seen = set()
    found = []

    for root, dirs, files in os.walk(folder, onerror=on_error, followlinks=True):
        token.raise_if_cancelled()
        real = os.path.normcase(os.path.realpath(root))
        # A link to a parent of the scanned folder would pull in everything around it.
        if real in seen or top.startswith(os.path.join(real, '')):
            dirs[:] = []
            continue
        seen.add(real)
        found.extend(os.path.join(root, name) for name in files if name.lower().endswith('.package'))

    return sorted(found, key=str.lower)


def _read_strings(path: str, source: str, destination: str, token: CancellationToken) -> tuple:
    """(source strings, other-language strings, destination strings), keyed by (base instance, string id)."""
    originals, fallback, translations = {}, {}, {}
    fallback_locale = None
    size = count = 0

    with DbpfPackage.read(path) as dbfile:
        if dbfile.package.get_header() is None:
            raise ValueError('Not a Sims 4 package.')
        dbfile.max_size = MAX_TABLE_BYTES

        for rid in dbfile.search_stbl():
            token.raise_if_cancelled()
            language = rid.language
            if language == destination:
                target = translations
            elif language == source:
                target = originals
            elif language and fallback_locale in (None, language):
                # Without the source language the app opens the first other one, so count that one.
                fallback_locale = language
                target = fallback
            else:
                continue
            resource = dbfile[rid]
            size += resource.locator.length  # reading costs time even when nothing comes out
            if size > MAX_TABLE_BYTES:
                raise ValueError('Too much text to scan in one package.')
            content = resource.content  # None for an unknown compression
            if content == b'':
                continue  # the app opens such a package too
            if not content or content[:6] != b'STBL\x05\x00':
                raise ValueError('Damaged or unsupported string table.')
            size += len(content)
            count += int.from_bytes(content[7:15], 'little')  # checked before the strings are built
            if size > MAX_TABLE_BYTES or count > MAX_STRINGS:
                raise ValueError('Too much text to scan in one package.')
            for sid, text in Stbl(rid, content).strings.items():
                if text:
                    target[(rid.base_instance, sid)] = text

    return originals, fallback, translations


def is_marked(path: str, destination: str) -> bool:
    """Whether the file name says the package is a translation into the destination language."""
    return '_' + destination.lower() in os.path.basename(path).lower()


# o-horn, u-horn and the tone-marked vowels (U+1EA0-U+1EF9) are written by Vietnamese only.
_VIETNAMESE = re.compile('[\u01a0\u01a1\u01af\u01b0\u1ea0-\u1ef9]')
# a-breve is also Romanian and d-bar also Croatian: they count only next to none of the letters below.
_SHARED = re.compile('[\u0102\u0103\u0110\u0111]')
# s and t with comma or cedilla, i-circumflex (Romanian); c, z and s with caron, c-acute (Croatian).
_NOT_VIETNAMESE = re.compile('[\u0218\u0219\u015e\u015f\u021a\u021b\u0162\u0163\u00ce\u00ee'
                             '\u010c\u010d\u0106\u0107\u017d\u017e\u0160\u0161]')

# Vietnamese vowels that other languages (French, Italian, Portuguese...) write too: they count only in a mostly
# Vietnamese file. shortcut: accented English left in such a file ("Café") counts too; compare with the mod if needed.
_ACCENTED = re.compile('[\u00c0-\u00c3\u00c8-\u00ca\u00cc\u00cd\u00d2-\u00d5\u00d9\u00da\u00dd\u0128\u0168'
                       '\u00e0-\u00e3\u00e8-\u00ea\u00ec\u00ed\u00f2-\u00f5\u00f9\u00fa\u00fd\u0129\u0169]')


def has_vietnamese(text: str) -> bool:
    # shortcut: Vietnamese only, and a string without any of these letters ("Con ma", "Bàn") counts as English;
    # add a word list if that undercounts real translations.
    text = unicodedata.normalize('NFC', text)
    return bool(_VIETNAMESE.search(text) or (_SHARED.search(text) and not _NOT_VIETNAMESE.search(text)))


def _is_other_language(strings: dict) -> bool:
    """Romanian or Croatian: their own letters are at least as common as the Vietnamese ones, not a few names."""
    texts = [unicodedata.normalize('NFC', text) for text in strings.values()]
    foreign = sum(1 for text in texts if _NOT_VIETNAMESE.search(text))
    return 0 < foreign >= sum(1 for text in texts if _VIETNAMESE.search(text))


def _is_vietnamese_file(strings: dict) -> bool:
    """Most of the text is Vietnamese. A few Vietnamese names do not make an English mod a translation."""
    if _is_other_language(strings):
        return False
    texts = [text for text in strings.values() if has_letters(text)]
    return sum(map(has_vietnamese, texts)) * 2 > len(texts)


def _is_translated_in_vietnamese_file(text: str) -> bool:
    """Names without any mark stay uncounted; numbers and symbols need no translating."""
    text = unicodedata.normalize('NFC', text)
    return (has_vietnamese(text) or not has_letters(text)
            or bool(_ACCENTED.search(text) and not _NOT_VIETNAMESE.search(text)))


def source_slot_translations(name: str, strings: dict, destination: str) -> dict:
    """The strings of a translation package's source slot that are translations into the destination language."""
    if is_marked(name, destination):
        return strings
    if destination != 'VI_VN':
        return {}
    return {key: text for key, text in strings.items() if _is_translated_in_vietnamese_file(text)}


def _is_translated(original: str, translation: str) -> bool:
    return translation != original or not has_letters(original)


def _build_rows(packages: list, destination: str) -> tuple:
    # "Save as package writes to the English slot" leaves the translation in the source slot; only the
    # language in the file name or, for Vietnamese, the text itself tells it from an original.
    vietnamese = destination == 'VI_VN'
    vietnamese_names = {
        name for _path, name, source, _fallback, _translations, _error in packages
        if vietnamese and _is_vietnamese_file(source)
    }
    translated_names = vietnamese_names | {package[1] for package in packages if is_marked(package[1], destination)}
    plain_keys = set()
    source_keys = set()  # keys that exist in the source language itself
    for _path, name, source, fallback, _translations, _error in packages:
        if name not in translated_names:
            source_keys.update(source)
            plain_keys.update(source or fallback)

    merged = []
    for path, name, source, fallback, translations, error in packages:
        originals = source or fallback
        other_language = False  # a translation pack for a language we are not scanning for
        # Source-slot strings that are Vietnamese count as translated, one by one.
        counted = set()
        if vietnamese and not _is_other_language(source):
            whole_file = name in translated_names  # its names and numbers need no translating
            counted = {key for key, text in source.items()
                       if has_vietnamese(text) or (whole_file and not has_letters(text))
                       or (name in vietnamese_names and _is_translated_in_vietnamese_file(text))}
        if name in translated_names and not translations and not plain_keys.isdisjoint(originals):
            originals, translations = {}, source_slot_translations(name, originals, destination)
        elif not source and not source_keys.isdisjoint(fallback):
            originals, other_language = {}, True
        merged.append((path, name, originals, translations, other_language, counted, error))
    packages = merged

    # shortcut: pairs by table instance and string id, so the experimental save that renames
    # instances is not recognised. Match on string id alone if users need that.
    index = {}
    all_originals = set()
    for _path, name, originals, translations, _other_language, _counted, _error in packages:
        all_originals.update(originals)
        for key, text in translations.items():
            index.setdefault(key, []).append((text, name))

    rows = []
    for path, name, originals, translations, other_language, counted, error in packages:
        if error:
            rows.append(ModScanRow(path, name, STATUS_UNREADABLE, error=error))
        elif originals:
            translated = 0
            used = set()
            for key, original in originals.items():
                if key in counted or (key in translations and _is_translated(original, translations[key])):
                    translated += 1
                    continue
                for text, other in index.get(key, ()):
                    if other != name and _is_translated(original, text):
                        translated += 1
                        used.add(other)
                        break
            if translated == len(originals):
                status = STATUS_COMPLETE
            else:
                status = STATUS_PARTIAL if translated else STATUS_UNTRANSLATED
            rows.append(ModScanRow(path, name, status, len(originals), translated, tuple(sorted(used))))
        elif other_language or not all_originals.isdisjoint(translations):
            rows.append(ModScanRow(path, name, STATUS_NO_TEXT, translation_file=True))
        elif translations:
            rows.append(ModScanRow(path, name, STATUS_COMPLETE, len(translations), len(translations)))
        else:
            rows.append(ModScanRow(path, name, STATUS_NO_TEXT))

    return tuple(rows)


def scan_mod_folder_task(
        token: CancellationToken,
        reporter: TaskReporter,
        request: ModScanRequest
) -> Tuple[ModScanRow, ...]:
    source = request.source_locale
    if source == request.destination_locale:
        source = 'ENG_US'

    unlisted = []
    paths = find_packages(request.folder, token, unlisted.append)
    packages = [
        (error.filename, os.path.join(os.path.relpath(error.filename, request.folder), ''), {}, {}, {},
         error.strerror or str(error))
        for error in unlisted
    ]

    for number, path in enumerate(paths, 1):
        token.raise_if_cancelled()
        name = os.path.relpath(path, request.folder)
        reporter.progress(number, len(paths), name)
        try:
            tables = _read_strings(path, source, request.destination_locale, token)
            packages.append((path, name, *tables, ''))
        except CancelledTask:
            raise
        except Exception as e:  # one damaged package must not stop the scan
            packages.append((path, name, {}, {}, {}, str(e) or type(e).__name__))

    return _build_rows(packages, request.destination_locale)
