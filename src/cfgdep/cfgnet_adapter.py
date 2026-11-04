"""Thin adapter around CfgNet; the only module that imports cfgnet.

CfgNet is used for artifact, option and value discovery only: each concept plugin's
parse_file() is called directly. No Network is built, so no linker ever runs.
Dockerfile ENV/ARG come from the `dockerfile` library that CfgNet's Docker plugin uses,
because the plugin truncates ENV values and can drop ENV instructions.
"""

import logging
import os
import re
from pathlib import Path

import dockerfile
from cfgnet.network.nodes import ArtifactNode, ValueNode
from cfgnet.plugins.concept.docker_plugin import DockerPlugin
from cfgnet.plugins.plugin_manager import PluginManager

from cfgdep.models import Artifact, Option

log = logging.getLogger(__name__)

SKIP_DIRS = {".git"}
COMPOSE_PORTS_KEY = re.compile(r"^services\.[^.]+\.ports$")
SHORT_PORT_MAPPING = re.compile(r"^(\d+):(\d+)$")


def scan(root: Path) -> tuple[list[Artifact], list[Option]]:
    """Discover artifacts and options below root (deterministic order)."""
    artifacts: list[Artifact] = []
    options: list[Option] = []
    for path in _walk(root):
        plugin = PluginManager.get_responsible_plugin(
            PluginManager.get_concept_plugins(), str(path)
        )
        if plugin is None:
            continue
        rel = path.relative_to(root).as_posix()
        try:
            node = plugin.parse_file(str(path), rel)
            lines = path.read_text(encoding="utf-8").splitlines()
            if isinstance(plugin, DockerPlugin):
                found = _options(node, rel, plugin.concept_name, lines, _raw_docker(path, rel))
                env_options, variables = _docker_env(path, rel)
                found = sorted(found + env_options, key=lambda o: o.line or 0)
            else:
                found, variables = _options(node, rel, plugin.concept_name, lines, None), {}
        except UnicodeDecodeError as error:
            log.warning("Skipping %s: %s", rel, error.reason)
            continue
        artifacts.append(Artifact(id=rel, technology=plugin.concept_name, variables=variables))
        options.extend(found)
    return artifacts, options


def _walk(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            yield Path(dirpath) / name


def _raw_docker(path: Path, rel: str) -> list[str]:
    """Re-run CfgNet's Docker plugin with its $VAR substitution disabled.

    Yields the raw source text for every value node, in the same order as a normal parse.
    """
    plugin = DockerPlugin()
    plugin.check_value_name = lambda value: value
    node = plugin.parse_file(str(path), rel)
    return [v.name for v in node.get_nodes(node_type=ValueNode)]


def _docker_env(path: Path, artifact: str) -> tuple[list[Option], dict[str, str]]:
    """ENV options plus ARG defaults and ENV values (raw, declaration order)."""
    try:
        commands = dockerfile.parse_file(str(path))
    except dockerfile.GoParseError:
        return [], {}  # CfgNet logs and yields an empty artifact for the same file
    options: list[Option] = []
    variables: dict[str, str] = {}
    for cmd in commands:
        if cmd.cmd == "ARG":
            for arg in cmd.value:
                name, has_default, default = arg.partition("=")
                if has_default:
                    variables[name] = default
        elif cmd.cmd == "ENV":
            for name, raw in zip(cmd.value[::2], cmd.value[1::2], strict=True):
                variables[name] = raw
                options.append(
                    Option(
                        id=f"{artifact}::ENV.{name}:{cmd.start_line}",
                        artifact=artifact,
                        key_path=f"ENV.{name}",
                        raw_value=raw,
                        value_type="ENVIRONMENT",  # the type CfgNet assigns to ENV options
                        line=cmd.start_line,
                        line_source="dockerfile",
                    )
                )
    return options, variables


def _options(
    node: ArtifactNode,
    artifact: str,
    technology: str,
    lines: list[str],
    raw_values: list[str] | None,
) -> list[Option]:
    values = node.get_nodes(node_type=ValueNode)
    if raw_values is not None and len(raw_values) != len(values):
        raise RuntimeError(f"Raw re-parse of {artifact} diverged from CfgNet's parse")
    options: list[Option] = []
    seen: dict[str, int] = {}
    for i, value in enumerate(values):
        option_node = value.parent
        key = value.get_options()
        if technology == "docker" and key.startswith("ENV."):
            continue  # replaced by _docker_env
        raw = raw_values[i] if raw_values is not None else value.name
        line, line_source = _line(option_node.location, key, technology, lines)
        value_type = value.config_type.name

        split = SHORT_PORT_MAPPING.match(raw)
        if technology == "docker-compose" and COMPOSE_PORTS_KEY.match(key) and split:
            # CfgNet only splits 4-digit mappings; split every HOST:CONTAINER the same way.
            parts = [(f"{key}.host", split[1]), (f"{key}.container", split[2])]
            value_type = "PORT"
        else:
            parts = [(key, raw)]

        for part_key, part_raw in parts:
            base = f"{artifact}::{part_key}:{line if line is not None else '?'}"
            seen[base] = seen.get(base, 0) + 1
            option_id = base if seen[base] == 1 else f"{base}#{seen[base]}"
            options.append(
                Option(
                    id=option_id,
                    artifact=artifact,
                    key_path=part_key,
                    raw_value=part_raw,
                    value_type=value_type,
                    line=line,
                    line_source=line_source,
                )
            )
    return options


def _line(location: object, key: str, technology: str, lines: list[str]) -> tuple[int | None, str]:
    # Locations are ints, digit strings, "Unknown", or e.g. "4, 5, and 6" for derived options.
    match = re.match(r"\d+", str(location))
    line = int(match[0]) if match else None
    if technology != "spring":
        return (line, "cfgnet") if line is not None else (None, "unknown")

    # CfgNet locates Spring keys by substring search; verify and re-locate if needed.
    pattern = _spring_key_pattern(key, lines)
    if line is not None and line <= len(lines) and pattern.match(lines[line - 1]):
        return line, "cfgnet"
    for number, text in enumerate(lines, start=1):
        if pattern.match(text):
            return number, "relocated"
    return None, "unknown"


def _spring_key_pattern(key: str, lines: list[str]) -> re.Pattern[str]:
    if any(re.match(rf"^\s*{re.escape(key)}\s*[=:]", text) for text in lines):
        return re.compile(rf"^\s*{re.escape(key)}\s*[=:]")  # properties file
    # shortcut: YAML keys are matched by last segment only; ambiguous for repeated leaf names.
    return re.compile(rf"^\s*-?\s*{re.escape(key.split('.')[-1])}\s*:")
