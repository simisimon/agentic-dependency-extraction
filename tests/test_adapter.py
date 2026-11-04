import json

from cfgdep.inventory import build_inventory
from conftest import FIXTURE, GROUND_TRUTH, option, write

# Ground-truth endpoints our inventory cannot represent (see M1 report).
UNREPRESENTABLE = {
    ("docker-compose.yml", "services.db"),  # mapping key without a value
}
DERIVED = {"ExecutableName", "ExecutableNameNoVersion", "ENTRYPOINT.exec_command"}


def test_artifacts_and_technologies(mini):
    assert {a.id: a.technology for a in mini.artifacts} == {
        "docker-compose.yml": "docker-compose",
        "pom.xml": "maven",
        "order-service/Dockerfile": "docker",
        "order-service/pom.xml": "maven",
        "order-service/src/main/resources/application-prod.properties": "spring",
        "order-service/src/main/resources/application.properties": "spring",
    }


def test_file_option_and_executable_name_kept(mini):
    file = option(mini, "order-service/Dockerfile", "file")
    assert (file.raw_value, file.line, file.line_source) == (
        "order-service/Dockerfile",
        None,
        "unknown",
    )
    assert option(mini, "order-service/pom.xml", "ExecutableName").raw_value == (
        "target/order-service.jar"
    )


def test_option_ids_unique(mini):
    ids = [o.id for o in mini.options]
    assert len(ids) == len(set(ids))


def test_lines_point_at_raw_values(mini):
    for o in mini.options:
        if o.key_path == "file":
            continue
        assert o.line is not None and o.line_source in ("cfgnet", "dockerfile"), o
        if o.key_path not in DERIVED:
            lines = (FIXTURE / o.artifact).read_text().splitlines()
            assert o.raw_value in _block(lines, o.line), o


def _block(lines, line):
    """The option's line plus, for a bare YAML key, its indented sequence items.

    CfgNet locates YAML sequence values at their key's line, not the item's line.
    """
    first = lines[line - 1]
    if not first.rstrip().endswith(":"):
        return first
    indent = len(first) - len(first.lstrip())
    block = [first]
    for text in lines[line:]:
        if len(text) - len(text.lstrip()) <= indent:
            break
        block.append(text)
    return "\n".join(block)


def test_ground_truth_endpoints_present(mini):
    by_key = {(o.artifact, o.key_path): o for o in mini.options}
    for dep in json.loads(GROUND_TRUTH.read_text()):
        for side in ("left", "right"):
            key = (dep[f"{side}_artifact"], dep[f"{side}_option"])
            value = dep[f"{side}_value"]
            if value is None or key in UNREPRESENTABLE:
                assert key not in by_key, key  # absent option (default-value) or not modelled
            else:
                assert by_key[key].resolved_value == value, key


def test_docker_raw_values_recovered(tmp_path):
    write(
        tmp_path,
        {
            "Dockerfile": (
                "FROM eclipse-temurin:17-jre\n"
                "ARG VERSION=1.0.0\n"
                "ENV APP_HOME=/app\n"
                "COPY target/app-$VERSION.jar $APP_HOME/app.jar\n"
            )
        },
    )
    inv = build_inventory(tmp_path)
    assert option(inv, "Dockerfile", "COPY.src").raw_value == "target/app-$VERSION.jar"
    assert option(inv, "Dockerfile", "COPY.dest").raw_value == "$APP_HOME/app.jar"
    assert inv.artifacts[0].variables == {"VERSION": "1.0.0", "APP_HOME": "/app"}


def test_dockerfile_env_from_library(tmp_path):
    # Each of these is truncated or dropped by CfgNet's own ENV handling.
    write(
        tmp_path,
        {
            "Dockerfile": (
                "FROM x\n"
                "ENV V=1.0.0 J=app-${VERSION}.jar U=http://h:80/p\n"
                'ENV Q="a.b c"\n'
                "ENV LEGACY value with spaces\n"
            )
        },
    )
    inv = build_inventory(tmp_path)
    env = {(o.key_path, o.raw_value, o.line) for o in inv.options if o.key_path.startswith("ENV.")}
    assert env == {
        ("ENV.V", "1.0.0", 2),
        ("ENV.J", "app-${VERSION}.jar", 2),
        ("ENV.U", "http://h:80/p", 2),
        ("ENV.Q", '"a.b c"', 3),
        ("ENV.LEGACY", "value with spaces", 4),
    }
    assert option(inv, "Dockerfile", "ENV.Q").resolved_value == "a.b c"
    lines = [o.line or 0 for o in inv.options]
    assert lines == sorted(lines)


def test_compose_short_ports_split(tmp_path):
    write(
        tmp_path,
        {
            "docker-compose.yml": (
                'services:\n  web:\n    ports:\n      - "80:8080"\n      - "127.0.0.1:9000:9000"\n'
            )
        },
    )
    inv = build_inventory(tmp_path)
    ports = {(o.key_path, o.raw_value, o.value_type) for o in inv.options}
    assert ("services.web.ports.host", "80", "PORT") in ports
    assert ("services.web.ports.container", "8080", "PORT") in ports
    assert ("services.web.ports", "127.0.0.1:9000:9000", "UNKNOWN") in ports  # kept raw


def test_spring_line_relocated(tmp_path):
    write(tmp_path, {"application.properties": "# server.port is set below\nserver.port=8080\n"})
    o = option(build_inventory(tmp_path), "application.properties", "server.port")
    assert (o.line, o.line_source) == (2, "relocated")


def test_git_directory_skipped(tmp_path):
    write(tmp_path, {".git/Dockerfile": "FROM x\n", "Dockerfile": "FROM y\n"})
    assert [a.id for a in build_inventory(tmp_path).artifacts] == ["Dockerfile"]
