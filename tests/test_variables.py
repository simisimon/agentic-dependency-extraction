from cfgdep.inventory import build_inventory
from conftest import option, write


def resolved(inv, artifact, key):
    o = option(inv, artifact, key)
    return o.resolved_value, o.resolution


def test_compose_interpolation(tmp_path):
    inv = build_inventory(
        write(
            tmp_path,
            {
                ".env": "NAME=svc\nEMPTY=\n",
                "docker-compose.yml": (
                    "services:\n"
                    "  web:\n"
                    "    image: app:${TAG:-latest}\n"
                    "    container_name: ${NAME}\n"
                    "    hostname: ${MISSING}\n"
                    "    working_dir: $${HOME}/x\n"
                    "    user: ${EMPTY-root}\n"
                    "    domainname: ${EMPTY:-example.org}\n"
                    "    stop_signal: ${NAME:?required}\n"
                ),
            },
        )
    )
    f = "docker-compose.yml"
    assert resolved(inv, f, "services.web.image") == ("app:latest", "resolved")
    assert resolved(inv, f, "services.web.container_name") == ("svc", "resolved")
    assert resolved(inv, f, "services.web.hostname") == (None, "unresolvable")
    assert resolved(inv, f, "services.web.working_dir") == ("${HOME}/x", "resolved")
    assert resolved(inv, f, "services.web.user") == ("", "resolved")
    assert resolved(inv, f, "services.web.domainname") == ("example.org", "resolved")
    assert resolved(inv, f, "services.web.stop_signal") == ("svc", "resolved")


def test_dockerfile_arg_env(tmp_path):
    inv = build_inventory(
        write(
            tmp_path,
            {
                "Dockerfile": (
                    "FROM eclipse-temurin:17-jre\n"
                    "ARG VERSION=1.0.0\n"
                    "ENV APP_HOME=/app JAR=$VERSION\n"
                    "COPY target/app-${VERSION}.jar $APP_HOME/\n"
                    "EXPOSE ${PORT}\n"
                    'ENV OPTS="-Xmx512m"\n'
                )
            },
        )
    )
    assert resolved(inv, "Dockerfile", "COPY.src") == ("target/app-1.0.0.jar", "resolved")
    assert resolved(inv, "Dockerfile", "COPY.dest") == ("/app/", "resolved")
    assert resolved(inv, "Dockerfile", "ENV.JAR") == ("1.0.0", "resolved")
    assert resolved(inv, "Dockerfile", "EXPOSE") == (None, "unresolvable")
    assert resolved(inv, "Dockerfile", "ENV.OPTS") == ("-Xmx512m", "literal")


def test_spring_placeholders(tmp_path):
    inv = build_inventory(
        write(
            tmp_path,
            {
                "application.properties": (
                    "app.name=shop\n"
                    "app.title=${app.name} service\n"
                    "server.port=${PORT:8080}\n"
                    "app.url=${UNDEFINED}\n"
                ),
                "application-prod.properties": "app.db=${app.name}-db\n",
            },
        )
    )
    base, prod = "application.properties", "application-prod.properties"
    assert resolved(inv, base, "app.title") == ("shop service", "resolved")
    assert resolved(inv, base, "server.port") == ("8080", "resolved")
    assert resolved(inv, base, "app.url") == (None, "unresolvable")
    assert resolved(inv, prod, "app.db") == ("shop-db", "resolved")


def test_other_technologies_marked_unresolvable(tmp_path):
    inv = build_inventory(
        write(
            tmp_path,
            {
                "pom.xml": (
                    "<project><artifactId>a</artifactId><version>${revision}</version></project>\n"
                )
            },
        )
    )
    assert resolved(inv, "pom.xml", "project.version") == (None, "unresolvable")
    assert resolved(inv, "pom.xml", "project.artifactId") == ("a", "literal")
