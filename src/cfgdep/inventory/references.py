"""Explicit cross-artifact references (build:, env_file, image:, COPY, Maven modules/parent)
plus technology naming conventions (Spring profile files, compose override files)."""

import posixpath
import re
from collections import defaultdict
from pathlib import PurePosixPath

from cfgdep.models import Artifact, Option, Reference

COMPOSE_SERVICE_KEY = re.compile(r"^services\.(?P<service>[^.]+)\.(?P<rest>.+)$")
SPRING_PROFILE_FILE = re.compile(r"^application-[^.]+\.(properties|ya?ml)$")
COMPOSE_OVERRIDE_FILE = re.compile(r"^docker-compose\.[^.]+\.yml$")


def extract(artifacts: list[Artifact], options: list[Option]) -> list[Reference]:
    ids = {a.id for a in artifacts}
    by_artifact: dict[str, list[Option]] = defaultdict(list)
    for option in options:
        by_artifact[option.artifact].append(option)

    references: list[Reference] = []
    build_contexts: dict[str, str] = {}  # Dockerfile path -> build context directory
    for artifact in artifacts:
        own = by_artifact[artifact.id]
        if artifact.technology == "docker-compose":
            references += _compose(artifact.id, own, ids, build_contexts)
        elif artifact.technology == "maven":
            references += _maven(artifact.id, own, ids)
        references += _conventions(artifact, ids)
    for artifact in artifacts:
        if artifact.technology == "docker":
            context = build_contexts.get(artifact.id, _dir(artifact.id))
            references += _docker(artifact.id, by_artifact[artifact.id], ids, context)
    return references


def _compose(compose: str, options: list[Option], ids: set[str], contexts: dict[str, str]):
    services: dict[str, dict[str, Option]] = defaultdict(dict)
    env_files: list[Option] = []
    for option in options:
        if match := COMPOSE_SERVICE_KEY.match(option.key_path):
            services[match["service"]].setdefault(match["rest"], option)
            if match["rest"] == "env_file":
                env_files.append(option)

    references = []
    for keys in services.values():
        build = keys.get("build") or keys.get("build.context")
        dockerfile_target = None
        if build is not None:
            dockerfile = keys.get("build.dockerfile")
            name = "Dockerfile"
            if dockerfile is not None and dockerfile.resolved_value is not None:
                name = dockerfile.resolved_value
            ref = _path_ref("build", compose, build, ids, name)
            if ref.target_path is not None and build.resolved_value is not None:
                contexts[ref.target_path] = posixpath.normpath(
                    posixpath.join(_dir(compose), build.resolved_value)
                )
            dockerfile_target = ref.target_artifact
            references.append(ref)
        if image := keys.get("image"):
            note = (
                "built from this service's build context" if dockerfile_target else "external image"
            )
            references.append(_ref("image", compose, image, None, dockerfile_target, note))
    for env_file in env_files:
        references.append(_path_ref("env_file", compose, env_file, ids))
    return references


def _docker(dockerfile: str, options: list[Option], ids: set[str], context: str):
    references = []
    stages = {o.resolved_value for o in options if o.key_path == "FROM.name"}
    from_stage_lines = {o.line for o in options if o.key_path.endswith(".--from")}
    for option in options:
        if option.key_path in ("FROM", "FROM.image") and option.resolved_value not in stages:
            references.append(_ref("image", dockerfile, option, None, None, "external image"))
        elif option.key_path in ("COPY.src", "ADD.src") and option.line not in from_stage_lines:
            references += _copy_refs(dockerfile, option, ids, context)
    return references


def _copy_refs(dockerfile: str, option: Option, ids: set[str], context: str):
    if option.resolved_value is None:
        return [_ref("copy", dockerfile, option, None, None, "unresolvable source path")]
    path = posixpath.normpath(posixpath.join(context, option.resolved_value))
    if path.startswith(".."):
        return [_ref("copy", dockerfile, option, path, None, "outside the project")]
    if path in ids:
        return [_ref("copy", dockerfile, option, path, path)]
    # a copied directory references every artifact below it
    below = sorted(i for i in ids if path == "." or i.startswith(path + "/"))
    if below:
        return [_ref("copy", dockerfile, option, path, target) for target in below]
    return [_ref("copy", dockerfile, option, path, None, "not a configuration artifact")]


def _maven(pom: str, options: list[Option], ids: set[str]):
    references = []
    keys = {o.key_path: o for o in options}
    for option in options:
        if option.key_path == "project.modules.module":
            references.append(_path_ref("maven_module", pom, option, ids, "pom.xml"))
    relative_path = keys.get("project.parent.relativePath")
    if relative_path is not None:
        references.append(_path_ref("maven_parent", pom, relative_path, ids, "pom.xml"))
    elif parent := keys.get("project.parent.artifactId"):
        path = posixpath.normpath(posixpath.join(_dir(pom), "..", "pom.xml"))
        target = path if path in ids else None
        references.append(
            _ref("maven_parent", pom, parent, path, target, "Maven default relativePath ../pom.xml")
        )
    return references


def _conventions(artifact: Artifact, ids: set[str]):
    name = PurePosixPath(artifact.id).name
    directory = _dir(artifact.id)
    if artifact.technology == "spring" and SPRING_PROFILE_FILE.match(name):
        candidates = ["application.properties", "application.yml", "application.yaml"]
        kind = "spring_profile"
    elif artifact.technology == "docker-compose" and COMPOSE_OVERRIDE_FILE.match(name):
        candidates = ["docker-compose.yml"]
        kind = "compose_override"
    else:
        return []
    return [
        Reference(
            kind=kind,
            source_artifact=artifact.id,
            source_option=None,
            raw=name,
            target_path=path,
            target_artifact=path,
            note="naming convention",
        )
        for path in (posixpath.normpath(posixpath.join(directory, c)) for c in candidates)
        if path in ids
    ]


def _path_ref(kind, source: str, option: Option, ids: set[str], file_in_dir: str | None = None):
    """Reference from an option whose value is a path relative to the source artifact."""
    if option.resolved_value is None:
        return _ref(kind, source, option, None, None, "unresolvable path")
    path = posixpath.normpath(posixpath.join(_dir(source), option.resolved_value))
    if file_in_dir is not None:
        path = posixpath.normpath(posixpath.join(path, file_in_dir))
    if path.startswith(".."):
        return _ref(kind, source, option, path, None, "outside the project")
    if path in ids:
        return _ref(kind, source, option, path, path)
    return _ref(kind, source, option, path, None, "not a configuration artifact")


def _ref(kind, source: str, option: Option, path, target, note=None) -> Reference:
    return Reference(
        kind=kind,
        source_artifact=source,
        source_option=option.id,
        raw=option.raw_value,
        target_path=path,
        target_artifact=target,
        note=note,
    )


def _dir(artifact: str) -> str:
    return posixpath.dirname(artifact) or "."
