"""LAYERPAL_* environment variables as aliases of BAMBUDDY_* (core/env_aliases.py)."""

import os
import subprocess
import sys
from pathlib import Path

from backend.app.core.env_aliases import apply_env_aliases


def test_layerpal_name_fills_in_the_bambuddy_one():
    env = {"LAYERPAL_LOCAL_LOGIN": "true", "PATH": "/bin"}

    assert apply_env_aliases(env) == ["BAMBUDDY_LOCAL_LOGIN"]
    assert env["BAMBUDDY_LOCAL_LOGIN"] == "true"
    assert env["LAYERPAL_LOCAL_LOGIN"] == "true"


def test_a_bambuddy_name_already_set_wins():
    env = {"LAYERPAL_OIDC_NAME": "New", "BAMBUDDY_OIDC_NAME": "Old"}

    assert apply_env_aliases(env) == []
    assert env["BAMBUDDY_OIDC_NAME"] == "Old"


def test_an_empty_bambuddy_value_still_counts_as_set():
    env = {"LAYERPAL_EXTERNAL_ROOTS": "/mnt/library", "BAMBUDDY_EXTERNAL_ROOTS": ""}

    apply_env_aliases(env)

    assert env["BAMBUDDY_EXTERNAL_ROOTS"] == ""


def test_other_names_and_the_bare_prefix_are_left_alone():
    env = {"LAYERPAL_": "x", "MY_LAYERPAL_THING": "y", "layerpal_lower": "z", "DATA_DIR": "/data"}

    assert apply_env_aliases(env) == []
    assert env == {"LAYERPAL_": "x", "MY_LAYERPAL_THING": "y", "layerpal_lower": "z", "DATA_DIR": "/data"}


def test_applied_when_the_backend_package_is_imported():
    """Set before config.py or any route reads the environment."""
    repo_root = Path(__file__).resolve().parents[4]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BAMBUDDY_", "LAYERPAL_"))}
    env["LAYERPAL_COMPOSE_DIR"] = "/opt/layerpal"
    code = "import os, backend.app; print(os.environ.get('BAMBUDDY_COMPOSE_DIR'))"

    result = subprocess.run(
        [sys.executable, "-c", code], cwd=repo_root, env=env, capture_output=True, text=True, check=True
    )

    assert result.stdout.strip() == "/opt/layerpal"
