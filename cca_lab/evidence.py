"""Recover typographic quote changes only when they identify a unique source span."""

PUNCTUATION = str.maketrans({'‘': "'", '’': "'", 'ʼ': "'", '“': '"', '”': '"',
                           '‐': '-', '‑': '-', '‒': '-', '–': '-', '—': '-'})


def canonical(value, escaped_quotes=False):
    chars, offsets = [], []
    for index, char in enumerate(value):
        if escaped_quotes and char == '\\' and index + 1 < len(value) and value[index + 1] in ('"', "'"):
            continue
        char = ' ' if char.isspace() else char.translate(PUNCTUATION)
        if char == ' ' and chars and chars[-1] == ' ':
            continue
        chars.append(char); offsets.append(index)
    return ''.join(chars), offsets


def source_quote(quote, text):
    if text is None:
        raise ValueError('Evidence quote is not an exact substring of the input text')
    if quote in text:
        start = text.index(quote)
        return quote, start, start + len(quote), False
    needle, _ = canonical(quote, escaped_quotes=True)
    haystack, offsets = canonical(text)
    start = haystack.find(needle)
    if not needle or start < 0 or haystack.find(needle, start + 1) >= 0:
        raise ValueError('Evidence quote is not an exact substring of the input text; no unique match after punctuation/spacing normalization. Copy a contiguous span from this task target, not shared context.')
    begin, end = offsets[start], offsets[start + len(needle) - 1] + 1
    return text[begin:end], begin, end, True
