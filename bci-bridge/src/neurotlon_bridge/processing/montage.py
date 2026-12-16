"""Выбор каналов потока по именам: порядок столбцов у разных приборов свой."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

OCCIPITAL = ("O1", "O2")
FRONTAL = ("Fp1", "Fp2")


def pick(
    data: NDArray[np.float64], labels: Sequence[str], names: Sequence[str]
) -> NDArray[np.float64]:
    """Столбцы `names` из (n, каналы); имя без учёта регистра, нет канала - не-числа."""
    where = {label.casefold(): index for index, label in enumerate(labels)}
    out = np.full((len(data), len(names)), np.nan)
    for column, name in enumerate(names):
        index = where.get(name.casefold())
        if index is not None and index < data.shape[1]:
            out[:, column] = data[:, index]
    return out
