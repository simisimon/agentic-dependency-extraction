
Technology:
    name: str
    version: Optional[str]

Artifact:
    name: str
    format: str
    filePattern: str
    technology: Technology

    Example: Spring Boot has two artifacts:
        application.properties (format: properties, filePattern: application*.properties)
        application.yml        (format: yaml,       filePattern: application*.{yml,yaml})
    Profile files (e.g. application-docker.yml) are covered by the file patterns.

Option:
    name: str
    defaultValue: Optional[str]
    technology: Technology
    artifacts: list[Artifact]

    An option belongs to a technology and can appear in several of its artifacts
    (e.g. server.port in both application.properties and application.yml).
    An option is identified by its technology and name.

Option names (placeholders):
    <name>: a named entity that the user defines in the artifact, e.g. <service>, <network>, <volume>, <secret>, <lib>
            Within one dependency, the same placeholder refers to the same entity.
            Numbered placeholders refer to possibly different entities, e.g. <service1>, <service2>.
    *:      a free, user-defined key, e.g. ENV.*, ARG.*
            In a dependency, * is replaced by the concrete key, e.g. ENV.JAVA_TOOL_OPTIONS.
    A parent path stands for the option group below it.

scope(enum):
    intra-technology: All options belong to the same technology (including options in the same artifact)
    cross-technology: The options belong to at least two different technologies

relation(enum):
    equal: Values must be identical
    not_equal: Values must differ
    less_than: The value of the lesser option must be strictly smaller than that of the greater option
    less_or_equal: The value of the lesser option must not exceed that of the greater option
    contains: One value must appear as part of another (e.g. host name inside a URL)
    derived_from: The value of the consumer option is computed from the value of the provider option
    refers_to: The value of the consumer option names an entity (name or path) that the provider option defines

operation(enum):
    network_endpoint: The values together identify the endpoint that is bound, connected to or forwarded
    authentication: The values are presented together to authenticate or unlock a protected resource
    path_composition: The values are joined into one file-system path or URL
    command_composition: The values are combined into the command line of the started process
    resource_capacity: The values are combined, typically arithmetically, into the size of a pool, queue, quota or storage budget
    timing: The values together determine when or after how long a lifecycle action happens
    dependency_resolution: The values are evaluated together when a dependency is identified and resolved
    build_execution: The values together determine what a build step does and when it runs

Direction (source and target):
    Every dependency has two lists of options, source and target.
    What the two sides mean depends on the kind of dependency:

    less_than, less_or_equal:  source = lesser,      target = greater
    contains:                  source = part,        target = whole (the part appears inside the whole)
    derived_from, refers_to:   source = provider,    target = consumer
    Override:                  source = overriding,  target = overridden
    ControlDependency:         source = controller,  target = controlled
    equal, not_equal,
    BehaviorDependency:        no direction; all options go into source, target stays empty

    Both sides can hold several options, e.g. derived_from with source = [project.artifactId, project.version]
    and target = [COPY.src].

Dependency:
    definition: str  (description of the dependency kind, the same for all dependencies of a kind; an OWL class description, not a property of a single dependency)
    rationale: str
    scope: scope
    source: list[Option]
    target: list[Option]


ValueRelationship(Dependency):
    definition: "The values of two or more options must satisfy a relation."
    rationale: str
    scope: scope
    relation: relation
    source: list[Option]
    target: list[Option]

Override(Dependency):
    definition: "When set, the value of the source option overrides the value of the target option."
    rationale: str
    scope: scope
    source: list[Option]
    target: list[Option]

ControlDependency(Dependency):
    definition: "The value of the source option decides whether the target option takes effect."
    rationale: str
    scope: scope
    source: list[Option]
    target: list[Option]

BehaviorDependency(Dependency):
    definition: "Two or more options together shape one behavior of the system due to an operation that is performed."
    rationale: str
    scope: scope
    operation: operation
    source: list[Option]
    target: list[Option]
