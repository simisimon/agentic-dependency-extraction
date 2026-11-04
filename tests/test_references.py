from cfgdep.inventory import build_inventory
from conftest import write


def refs(inv):
    return {(r.kind, r.source_artifact, r.target_path, r.target_artifact) for r in inv.references}


def test_mini_references(mini):
    assert refs(mini) == {
        ("build", "docker-compose.yml", "order-service/Dockerfile", "order-service/Dockerfile"),
        ("image", "docker-compose.yml", None, None),
        ("image", "order-service/Dockerfile", None, None),
        ("maven_module", "pom.xml", "order-service/pom.xml", "order-service/pom.xml"),
        ("maven_parent", "order-service/pom.xml", "pom.xml", "pom.xml"),
        (
            "spring_profile",
            "order-service/src/main/resources/application-prod.properties",
            "order-service/src/main/resources/application.properties",
            "order-service/src/main/resources/application.properties",
        ),
        ("copy", "order-service/Dockerfile", "order-service/target/order-service-1.0.0.jar", None),
    }


def test_compose_build_copy_env_file_override(tmp_path):
    inv = build_inventory(
        write(
            tmp_path,
            {
                "docker-compose.yml": (
                    "services:\n"
                    "  app:\n"
                    "    build:\n"
                    "      context: ./${DIR:-svc}\n"
                    "    image: shop/app\n"
                    "    env_file: .env\n"
                    "  other:\n"
                    "    build: ${UNSET}\n"
                ),
                "docker-compose.override.yml": "services:\n  app:\n    mem_limit: 1g\n",
                "svc/Dockerfile": (
                    "FROM maven:3 AS build\n"
                    "FROM build\n"
                    "COPY config/ /app/config/\n"
                    "COPY --from=build /x.jar /app.jar\n"
                ),
                "svc/config/application.properties": "server.port=8080\n",
            },
        )
    )
    assert refs(inv) == {
        ("build", "docker-compose.yml", "svc/Dockerfile", "svc/Dockerfile"),
        ("image", "docker-compose.yml", None, "svc/Dockerfile"),
        ("env_file", "docker-compose.yml", ".env", None),
        ("build", "docker-compose.yml", None, None),  # unresolvable ${UNSET}
        (
            "compose_override",
            "docker-compose.override.yml",
            "docker-compose.yml",
            "docker-compose.yml",
        ),
        ("image", "svc/Dockerfile", None, None),  # FROM maven:3; FROM build is a stage
        ("copy", "svc/Dockerfile", "svc/config", "svc/config/application.properties"),
    }
