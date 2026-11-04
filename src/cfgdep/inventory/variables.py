"""Variable resolution: compose interpolation, Dockerfile ARG/ENV, Spring placeholders.

Values that cannot be resolved from the repository alone are marked "unresolvable";
nothing is guessed (in particular, no shell environment is consulted).
"""

import re
from pathlib import Path, PurePosixPath

from cfgdep.models import Artifact, Option

# $VAR, ${VAR}, ${VAR:-default}, ${VAR-default}, ${VAR:?err}, ${VAR:+alt}, ...
SHELL_VAR = re.compile(r"\$(?:\{(?P<braced>\w+)(?:(?P<op>:?[-?+])(?P<arg>[^}]*))?\}|(?P<bare>\w+))")
# innermost ${key} or ${key:default}
SPRING_PLACEHOLDER = re.compile(r"\$\{(?P<key>[^${}:]+)(?::(?P<default>[^${}]*))?\}")
SPRING_BASE = ("application.properties", "application.yml", "application.yaml")
MAX_DEPTH = 10


def resolve(root: Path, artifacts: list[Artifact], options: list[Option]) -> list[Option]:
    by_artifact: dict[str, list[Option]] = {}
    for option in options:
        by_artifact.setdefault(option.artifact, []).append(option)
    technology = {a.id: a.technology for a in artifacts}
    docker_env = {a.id: _docker_env(a.variables) for a in artifacts if a.technology == "docker"}
    compose_env = {a.id: _dotenv(root, a.id) for a in artifacts if a.technology == "docker-compose"}
    spring_props = {
        a.id: _spring_lookup(a.id, by_artifact) for a in artifacts if a.technology == "spring"
    }

    resolved: list[Option] = []
    for option in options:
        tech = technology[option.artifact]
        if tech == "docker":
            value = _shell(option.raw_value, docker_env[option.artifact].get)
            value = None if value is None else _unquote(value)
        elif tech == "docker-compose":
            value = _compose(option.raw_value, compose_env[option.artifact].get)
        elif tech == "spring":
            value = _spring(option.raw_value, spring_props[option.artifact])
        else:
            # shortcut: no resolver for other technologies; any ${...} is marked unresolvable.
            value = None if "${" in option.raw_value else option.raw_value

        if value is None:
            update = {"resolved_value": None, "resolution": "unresolvable"}
        else:
            changed = value != option.raw_value and value != _unquote(option.raw_value)
            update = {"resolved_value": value, "resolution": "resolved" if changed else "literal"}
        resolved.append(option.model_copy(update=update))
    return resolved


def _shell(text: str, lookup) -> str | None:
    """Expand POSIX-style variables; None if any variable is unset and has no default."""
    unresolved = False

    def substitute(match: re.Match[str]) -> str:
        nonlocal unresolved
        name = match["braced"] or match["bare"]
        op, arg = match["op"], match["arg"] or ""
        value = lookup(name)
        if op in (":-", "-"):
            if value is None or (op == ":-" and value == ""):
                return arg
        elif op in (":+", "+"):
            return arg if value is not None and (op == "+" or value != "") else ""
        if value is None:
            unresolved = True
            return match[0]
        return value

    result = SHELL_VAR.sub(substitute, text)
    return None if unresolved else result


def _docker_env(variables: dict[str, str]) -> dict[str, str | None]:
    # shortcut: uses the plugin's final ARG/ENV map, ignoring declaration order, build
    # stages and build args from compose; upgrade if multi-stage Dockerfiles matter.
    env: dict[str, str | None] = {}
    for name, raw in variables.items():
        value = _shell(raw, env.get)
        env[name] = None if value is None else _unquote(value)
    return env


def _compose(text: str, lookup) -> str | None:
    # "$$" is an escaped literal "$"
    parts = [_shell(part, lookup) for part in text.split("$$")]
    return None if None in parts else "$".join(parts)


def _dotenv(root: Path, compose_artifact: str) -> dict[str, str]:
    """Read the .env file next to the compose file (compose's default project directory)."""
    path = root / PurePosixPath(compose_artifact).parent / ".env"
    if not path.is_file():
        return {}
    env = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            env[name.strip()] = _unquote(value.strip())
    return env


def _spring_lookup(artifact: str, by_artifact: dict[str, list[Option]]) -> dict[str, str]:
    """Properties of the artifact itself, falling back to the base application.* next to it."""
    directory = PurePosixPath(artifact).parent
    lookup: dict[str, str] = {}
    for name in reversed(SPRING_BASE):
        for option in by_artifact.get((directory / name).as_posix(), []):
            lookup[option.key_path] = option.raw_value
    for option in by_artifact.get(artifact, []):
        lookup[option.key_path] = option.raw_value
    return lookup


def _spring(text: str, lookup: dict[str, str], depth: int = 0) -> str | None:
    if depth > MAX_DEPTH:
        return None
    while match := SPRING_PLACEHOLDER.search(text):
        key, default = match["key"].strip(), match["default"]
        value = lookup.get(key)
        value = _spring(value, lookup, depth + 1) if value is not None else default
        if value is None:
            return None
        text = text[: match.start()] + value + text[match.end() :]
    return text


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value
