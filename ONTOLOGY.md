# Ontology of configuration dependencies

The ontology is defined in [`ontology/configuration-dependencies.ttl`](ontology/configuration-dependencies.ttl), with SHACL shapes in [`ontology/shapes.ttl`](ontology/shapes.ttl).

### Technology

| Property | Type |
|---|---|
| `name` | `str` |
| `version` | `Optional[str]` |

### Artifact

| Property | Type |
|---|---|
| `name` | `str` |
| `format` | `str` |
| `filePatterns` | `list[str]` |
| `technology` | `Technology` |

Each technology has one artifact. Its `name` is the default file, and `filePatterns` covers all variants of that file.

> **Example:** Spring Boot has one artifact, `application.properties` (default format: `properties`), with the file patterns `application.properties`, `application.yml`, `application.yaml`, `application-*.properties`, `application-*.yml` and `application-*.yaml`. Profile files such as `application-docker.yml` are covered by these patterns.

### Option

| Property | Type |
|---|---|
| `name` | `str` |
| `defaultValue` | `Optional[str]` |
| `technology` | `Technology` |
| `artifacts` | `list[Artifact]` |

An option belongs to a technology and appears in that technology's artifact (e.g. `server.port` in `application.properties` or `application.yml`). An option is identified by its technology and name.

#### Option names and placeholders

| Placeholder | Meaning |
|---|---|
| `<name>` | A named entity that the user defines in the artifact, e.g. `<service>`, `<network>`, `<volume>`, `<secret>`, `<lib>`. Within one dependency, the same placeholder refers to the same entity. Numbered placeholders refer to possibly different entities, e.g. `<service1>`, `<service2>`. |
| `*` | A free, user-defined key, e.g. `ENV.*`, `ARG.*`. In a dependency, `*` is replaced by the concrete key, e.g. `ENV.JAVA_TOOL_OPTIONS`. |

A parent path stands for the option group below it.

### Enumerations

#### `scope`

| Value | Meaning |
|---|---|
| `intra-technology` | All options belong to the same technology (including options in the same artifact). |
| `cross-technology` | The options belong to at least two different technologies. |

#### `relation`

| Value | Meaning |
|---|---|
| `equal` | Values must be identical. |
| `not_equal` | Values must differ. |
| `less_than` | The value of the lesser option must be strictly smaller than that of the greater option. |
| `less_or_equal` | The value of the lesser option must not exceed that of the greater option. |
| `contains` | One value must appear as part of another (e.g. host name inside a URL). |
| `derived_from` | The value of the consumer option is computed from the value of the provider option. |
| `refers_to` | The value of the consumer option names an entity (name or path) that the provider option defines. |

#### `operation`

| Value | Meaning |
|---|---|
| `network_endpoint` | The values together identify the endpoint that is bound, connected to or forwarded. |
| `authentication` | The values are presented together to authenticate or unlock a protected resource. |
| `path_composition` | The values are joined into one file-system path or URL. |
| `command_composition` | The values are combined into the command line of the started process. |
| `resource_capacity` | The values are combined, typically arithmetically, into the size of a pool, queue, quota or storage budget. |
| `timing` | The values together determine when or after how long a lifecycle action happens. |
| `dependency_resolution` | The values are evaluated together when a dependency is identified and resolved. |
| `build_execution` | The values together determine what a build step does and when it runs. |

### Direction (source and target)

Every dependency has two lists of options, `source` and `target`. What the two sides mean depends on the kind of dependency:

| Kind / relation | `source` | `target` |
|---|---|---|
| `less_than`, `less_or_equal` | lesser | greater |
| `contains` | part | whole (the part appears inside the whole) |
| `derived_from`, `refers_to` | provider | consumer |
| `Override` | overriding | overridden |
| `ControlDependency` | controller | controlled |
| `equal`, `not_equal`, `BehavioralDependency` | no direction: all options go into `source` | stays empty |

Both sides can hold several options, e.g. `derived_from` with `source = [project.artifactId, project.version]` and `target = [COPY.src]`.

### Dependency

| Property | Type | Description |
|---|---|---|
| `definition` | `str` | Description of the dependency kind, the same for all dependencies of a kind (an OWL class description, not a property of a single dependency). |
| `rationale` | `str` | |
| `scope` | `scope` | |
| `source` | `list[Option]` | |
| `target` | `list[Option]` | |

There are four kinds of dependency. Each inherits all properties of `Dependency`.

| Kind | Definition | Additional property |
|---|---|---|
| `ValueRelationship` | The values of two or more options must satisfy a relation. | `relation: relation` |
| `Override` | When set, the value of the source option overrides the value of the target option. | |
| `ControlDependency` | The value of the source option decides whether the target option takes effect. | |
| `BehavioralDependency` | Two or more options together shape one behavior of the system due to an operation that is performed. | `operation: operation` |