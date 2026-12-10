# -*- coding: utf-8 -*-

import re
from collections import Counter
from dataclasses import dataclass
from typing import Iterator


TOKEN_BRACE = 'brace'
TOKEN_LINEBREAK = 'linebreak'
TOKEN_NUMBER = 'number'
TOKEN_SIM = 'sim'
TOKEN_TAG = 'tag'

TOKEN_PATTERN = re.compile(
    r'(?P<linebreak>(?:\\n)+)'
    r'|(?P<tag></?[A-Za-z][^<>]*>)'
    r'|(?P<brace>\{[^{}]+\})'
)
CONDITIONAL_TOKEN_PATTERN = re.compile(r'\{([MFSP]\d*)\.[^{}]*\}')


@dataclass(frozen=True)
class HighlightToken:
    start: int
    end: int
    text: str
    kind: str


@dataclass(frozen=True)
class TokenValidationResult:
    missing: tuple[str, ...] = ()
    extra: tuple[str, ...] = ()
    order_mismatch: bool = False
    linebreak_mismatch: bool = False

    @property
    def ok(self) -> bool:
        return not self.missing and not self.extra and not self.order_mismatch and not self.linebreak_mismatch

    def summary(self) -> str:
        if self.ok:
            return 'Token check: OK'

        parts = []
        if self.missing:
            parts.append(f'Missing {len(self.missing)}')
        if self.extra:
            parts.append(f'Extra {len(self.extra)}')
        if self.linebreak_mismatch:
            parts.append('Line breaks differ')
        if self.order_mismatch:
            parts.append('Order differs')
        return 'Token check: ' + ' | '.join(parts)

    def details(self) -> str:
        if self.ok:
            return 'All source tokens are preserved in the translation draft.'

        parts = []
        if self.missing:
            parts.append('Missing: ' + ', '.join(self.missing))
        if self.extra:
            parts.append('Extra: ' + ', '.join(self.extra))
        if self.linebreak_mismatch:
            parts.append('Line-break count differs')
        if self.order_mismatch:
            parts.append('Token order differs')
        return '; '.join(parts)


def iter_highlight_tokens(text: str) -> Iterator[HighlightToken]:
    for match in TOKEN_PATTERN.finditer(text or ''):
        token = match.group(0)
        yield HighlightToken(
            start=match.start(),
            end=match.end(),
            text=token,
            kind=classify_token(token),
        )


def validate_translation_tokens(source: str, translation: str) -> TokenValidationResult:
    source_tokens = tuple(token.text for token in iter_highlight_tokens(source))
    translation_tokens = tuple(token.text for token in iter_highlight_tokens(translation))
    source_keys = tuple(token_compare_key(token) for token in source_tokens)
    translation_keys = tuple(token_compare_key(token) for token in translation_tokens)

    missing = __unmatched(source_tokens, Counter(source_keys) - Counter(translation_keys))
    extra = __unmatched(translation_tokens, Counter(translation_keys) - Counter(source_keys))
    order_mismatch = not missing and not extra and source_keys != translation_keys
    linebreak_mismatch = __linebreak_count(source_tokens) != __linebreak_count(translation_tokens)

    return TokenValidationResult(
        missing=missing,
        extra=extra,
        order_mismatch=order_mismatch,
        linebreak_mismatch=linebreak_mismatch,
    )


def token_compare_key(token: str) -> str:
    # {M0.he}{F0.she} and {S0.was}{P0.were} carry text that translators must translate; compare only the selector.
    match = CONDITIONAL_TOKEN_PATTERN.fullmatch(token)
    return f'{{{match.group(1)}.*}}' if match else token


def __unmatched(tokens: tuple[str, ...], keys: Counter) -> tuple[str, ...]:
    unmatched = []
    for token in tokens:
        key = token_compare_key(token)
        if keys[key] > 0:
            keys[key] -= 1
            unmatched.append(token)
    return tuple(unmatched)


def split_dropped_plural_pairs(missing: tuple[str, ...],
                               extra: tuple[str, ...] = ()) -> tuple[tuple[str, ...], tuple[str, ...]]:
    # Languages without plural forms may drop a whole {S0.x}{P0.y} pair; a half-dropped pair is still an error,
    # and so is a pair re-pointed to another argument ({S0}{P0} -> {S1}{P1}).
    if any(__plural_partner(token) for token in extra):
        return missing, ()
    selectors = {CONDITIONAL_TOKEN_PATTERN.fullmatch(token).group(1)
                 for token in missing if CONDITIONAL_TOKEN_PATTERN.fullmatch(token)}
    dropped = tuple(token for token in missing if __plural_partner(token) in selectors)
    kept = tuple(token for token in missing if token not in dropped)
    return kept, dropped


def __plural_partner(token: str) -> str:
    match = CONDITIONAL_TOKEN_PATTERN.fullmatch(token)
    if not match or match.group(1)[0] not in 'SP':
        return ''
    selector = match.group(1)
    return ('P' if selector[0] == 'S' else 'S') + selector[1:]


def __linebreak_count(tokens: tuple[str, ...]) -> int:
    # Count escaped line breaks inside any token too, e.g. {M0.he\\nthere}.
    return sum(token.count('\\n') for token in tokens)


def classify_token(token: str) -> str:
    if not token:
        return TOKEN_BRACE

    if token.startswith('\\n'):
        return TOKEN_LINEBREAK
    if token.startswith('<') and token.endswith('>'):
        return TOKEN_TAG
    if token.startswith('{') and token.endswith('}'):
        lowered = token.lower()
        if any(marker in lowered for marker in ('.number', '.money', '.currency', '.decimal', '.integer')):
            return TOKEN_NUMBER
        if '.sim' in lowered or 'simfirstname' in lowered or 'simlastname' in lowered:
            return TOKEN_SIM
    return TOKEN_BRACE
