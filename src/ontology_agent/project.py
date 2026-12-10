"""Read-only view of a project's CfgNet network, plus the navigation tools the agent calls.

The tools only return what CfgNet parsed (technologies, artifacts, options, values) and
raw file text. They never return CfgNet's links between options, so the agent gets no
candidate dependencies from a heuristic.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from cfgnet.network.network import Network
from cfgnet.network.network_configuration import NetworkConfiguration
from cfgnet.network.nodes import ArtifactNode

MAX_LIMIT = 200
MAX_FILE_LINES = 400
MAX_SEARCH_HITS = 50


@dataclass(frozen=True)
class OptionValue:
    technology: str  # CfgNet concept name, e.g. "spring"
    path: str  # file path relative to the project root
    key: str  # concrete option key, e.g. "services.app.ports.container"
    value: str
    line: str  # CfgNet location; usually a line number, sometimes text such as "5 and 6"

    def as_dict(self) -> dict:
        return {"key": self.key, "value": self.value, "line": self.line}


def build_network(project_root: str | Path) -> Network:
    """Run CfgNet on a project (it must be a git repository)."""
    cfg = NetworkConfiguration(
        project_root_abs=str(Path(project_root).resolve()),
        enable_static_blacklist=False,
        enable_internal_links=False,
        enable_all_conflicts=False,
        enable_file_type_plugins=False,
        system_level=False,
    )
    return Network.init_network(cfg=cfg)


class Project:
    """The CfgNet network of one project and the tools over it."""

    def __init__(self, network: Network):
        self.root = Path(network.project_root).resolve()
        self.name = network.project_name
        self.artifacts: dict[str, ArtifactNode] = {}
        self.options: dict[str, list[OptionValue]] = {}  # path -> options in file order
        self.by_technology: dict[str, list[str]] = defaultdict(list)  # technology -> paths

        for artifact in sorted(network.get_nodes(ArtifactNode), key=lambda a: a.rel_file_path):
            path = artifact.rel_file_path
            self.artifacts[path] = artifact
            self.by_technology[artifact.concept_name].append(path)
            self.options[path] = [
                OptionValue(artifact.concept_name, path, p["option"], str(p["value"]), str(p["line"]))
                for p in artifact.get_pairs()
                if p["option"] != "file"  # CfgNet adds the file path itself as an option
            ]

        # Coverage, filled while the agent works (written to coverage.json).
        self.opened: set[str] = set()  # files whose options or text the agent looked at
        self.seen: set[tuple[str, str]] = set()  # (path, key) returned to the agent

    @classmethod
    def from_path(cls, project_root: str | Path) -> Project:
        return cls(build_network(project_root))

    # -- lookup used by report validation -----------------------------------------
    def resolve(self, path: str, key: str, line: str | int | None = None) -> OptionValue:
        if path not in self.options:
            raise LookupError(f"Unknown artifact {path!r}. Use list_artifacts to see the files.")
        matches = [o for o in self.options[path] if o.key == key]
        if line is not None:
            matches = [o for o in matches if o.line == str(line)]
        if not matches:
            raise LookupError(f"Option {key!r} does not exist in {path!r}. Use get_options to see its options.")
        if len(matches) > 1:
            lines = ", ".join(o.line for o in matches)
            raise LookupError(f"Option {key!r} appears several times in {path!r} (lines {lines}); pass line.")
        return matches[0]

    # -- tools ------------------------------------------------------------------
    def list_technologies(self) -> list[dict]:
        return [
            {"technology": tech, "artifacts": len(paths), "options": sum(len(self.options[p]) for p in paths)}
            for tech, paths in sorted(self.by_technology.items())
        ]

    def list_artifacts(self, technology: str) -> list[dict] | dict:
        if technology not in self.by_technology:
            return {"error": f"Unknown technology {technology!r}. Known: {sorted(self.by_technology)}"}
        return [{"path": p, "options": len(self.options[p])} for p in self.by_technology[technology]]

    def get_options(self, path: str, prefix: str | None = None, offset: int = 0, limit: int = 100) -> dict:
        if path not in self.options:
            return {"error": f"Unknown artifact {path!r}. Use list_artifacts to see the files."}
        limit = max(1, min(int(limit), MAX_LIMIT))
        offset = max(0, int(offset))
        options = [o for o in self.options[path] if not prefix or o.key.startswith(prefix)]
        page = options[offset : offset + limit]
        self.opened.add(path)
        self.seen.update((o.path, o.key) for o in page)
        result = {
            "path": path,
            "technology": self.artifacts[path].concept_name,
            "total": len(options),
            "options": [o.as_dict() for o in page],
        }
        if offset + limit < len(options):
            result["next_offset"] = offset + limit
        return result

    def read_file(self, path: str, start_line: int = 1, end_line: int | None = None) -> dict:
        file = (self.root / path).resolve()
        if not file.is_relative_to(self.root) or not file.is_file():
            return {"error": f"No file {path!r} in the project."}
        lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(1, int(start_line))
        end = len(lines) if end_line is None else min(int(end_line), len(lines))
        end = min(end, start + MAX_FILE_LINES - 1)
        self.opened.add(path)
        result = {
            "path": path,
            "total_lines": len(lines),
            "text": "\n".join(f"{n}: {lines[n - 1]}" for n in range(start, end + 1)),
        }
        if end < len(lines):
            result["next_start_line"] = end + 1
        return result

    def search(self, text: str, technology: str | None = None) -> dict:
        """Literal, case-insensitive substring match over option keys and values."""
        needle = text.lower()
        hits = [
            o
            for path, options in self.options.items()
            if technology is None or self.artifacts[path].concept_name == technology
            for o in options
            if needle in o.key.lower() or needle in o.value.lower()
        ]
        shown = hits[:MAX_SEARCH_HITS]
        self.seen.update((o.path, o.key) for o in shown)
        return {
            "total": len(hits),
            "hits": [{"technology": o.technology, "path": o.path, **o.as_dict()} for o in shown],
            **({"truncated": True} if len(hits) > len(shown) else {}),
        }

    def coverage(self) -> dict:
        all_options = {(o.path, o.key) for options in self.options.values() for o in options}
        return {
            "artifacts_total": len(self.artifacts),
            "artifacts_opened": sorted(self.opened & set(self.artifacts)),
            "artifacts_never_opened": sorted(set(self.artifacts) - self.opened),
            "options_total": len(all_options),
            "options_seen": len(self.seen & all_options),
            "seen": sorted(f"{p}::{k}" for p, k in self.seen),
        }
