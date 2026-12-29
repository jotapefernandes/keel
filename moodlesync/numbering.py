"""Numeracao estavel: numeros ja atribuidos nunca mudam."""
from __future__ import annotations

from itertools import product
from string import ascii_lowercase
from .i18n import tr

STEP = 10


def label(number: int, suffix: str) -> str:
    return "%03d%s" % (number, suffix)


def _between(lo: tuple, hi: tuple, count: int, used: set) -> list:
    """count posicoes livres, em ordem, estritamente entre lo e hi."""
    whole = [(n, "") for n in range(lo[0], hi[0] + 1)
             if n > 0 and lo < (n, "") < hi and (n, "") not in used]
    if len(whole) >= count:
        size = len(whole) + 1
        return [whole[(i + 1) * size // (count + 1) - 1] for i in range(count)]
    suffixes = [""]
    for width in range(1, 5):
        # o sufixo nunca termina em 'a', para sempre sobrar espaco antes dele
        suffixes += ["".join(head) + tail
                     for head in product(ascii_lowercase, repeat=width - 1)
                     for tail in ascii_lowercase[1:]]
        found = sorted(
            (n, s) for n in range(lo[0], hi[0] + 1) for s in suffixes
            if lo < (n, s) < hi and (n, s) not in used)
        if len(found) >= count:
            return found[:count]
    raise ValueError(tr('sem espaco de numeracao; use Renumerar', 'no numbering room left; use Renumber'))


def assign(existing: dict[str, tuple[int, str]],
           ordered_keys: list[str]) -> dict[str, tuple[int, str]]:
    """Numeros para as chaves de ordered_keys que nao estao em existing (uma pasta)."""
    used = set(existing.values())
    result: dict[str, tuple[int, str]] = {}
    previous = (0, "")
    index = 0
    total = len(ordered_keys)
    while index < total:
        key = ordered_keys[index]
        if key in existing:
            previous = existing[key]
            index += 1
            continue
        end = index
        while end < total and ordered_keys[end] not in existing:
            end += 1
        run = list(dict.fromkeys(ordered_keys[index:end]))
        higher = [u for u in used if u > previous]
        if end == total or not higher:
            start = max((u[0] for u in used), default=0) // STEP + 1
            slots = [((start + i) * STEP, "") for i in range(len(run))]
        else:
            slots = _between(previous, min(higher), len(run), used)
        for new_key, slot in zip(run, slots):
            result[new_key] = slot
            used.add(slot)
        previous = slots[-1]
        index = end
    return result
