"""LAYERPAL_* environment variables, accepted as aliases of the BAMBUDDY_* ones.

The code reads BAMBUDDY_<X> everywhere it did upstream. Before any of it runs,
each LAYERPAL_<X> fills in BAMBUDDY_<X> when that is not set, so an operator
can use either name and a BAMBUDDY_<X> already set wins. backend/app/__init__.py
applies it, so it is in place before any backend.app module reads the environment.
"""

import os
from collections.abc import MutableMapping

ALIAS_PREFIX = "LAYERPAL_"
TARGET_PREFIX = "BAMBUDDY_"


def apply_env_aliases(environ: MutableMapping[str, str] | None = None) -> list[str]:
    """Copy each LAYERPAL_<X> to an unset BAMBUDDY_<X>; return the names set."""
    env = os.environ if environ is None else environ
    applied = []
    for key, value in list(env.items()):
        if not key.startswith(ALIAS_PREFIX) or key == ALIAS_PREFIX:
            continue
        target = TARGET_PREFIX + key[len(ALIAS_PREFIX) :]
        if target not in env:
            env[target] = value
            applied.append(target)
    return applied
