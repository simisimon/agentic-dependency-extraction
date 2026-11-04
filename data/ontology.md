# Configuration Dependency Ontology

Version 1.5.0

Ontology of configuration dependencies across options encoded in technology-specific configuration artifacts (e.g. pom.xml, Dockerfile, docker-compose.yml, application.properties, package.json, tsconfig.json, .travis.yml).

## Core concepts

### Technology

A tool, framework or platform configured through its own artifacts (e.g. Maven, Docker, Docker Compose, Spring, Node.js, TSconfig, Travis CI).

### Configuration artifact

A file whose syntax and semantics are defined by exactly one technology and that encodes configuration options and their values (e.g. a Dockerfile, a pom.xml).

### Configuration option

A command, key, identifier or setting specified in exactly one configuration artifact.

### Configuration value

The concrete value assigned to a configuration option, exactly as written in the artifact or as composed by the technology's rules.

### Configuration type

The semantic type of a configuration option, inferred from the option name and value (e.g. port, version number, username, file path, URL). Options with different types must not be linked as value-equality dependencies even if their literal values coincide.

## Configuration dependencies

### Configuration dependency

An n-ary configuration constraint among two or more configuration options, each encoded in a technology-specific artifact, such that the admissible value of one option depends on the value of the other(s).

Every configuration dependency is classified in two independent ways: by technology span and by form.

### Classification by technology span

Every dependency is exactly one of:

- **Cross-technology dependency**: A dependency whose involved options are encoded in artifacts of at least two different technologies (e.g. Maven and Docker).
- **Intra-technology dependency**: A dependency whose involved options all belong to artifacts of the same technology (possibly different files, e.g. modules of a multi-module Maven build).

### Classification by form

The forms are mutually exclusive:

- **Value dependency**: The values of the involved options must satisfy a constraint over those values. The constraint is (1) numeric: an arithmetic expression or comparison (=, !=, <, <=, >, >=) over the values; (2) logical: a Boolean expression (and, or, not, implies) over the values; (3) set-based: membership, inclusion or equality of values seen as sets or strings.
- **Control dependency**: Whether one or more options take effect depends on the value of a controlling option.
- **Overwrite dependency**: The same setting can be specified in several artifacts and one value overrides the others according to a technology-defined precedence order.
- **Default-value dependency**: An option that is absent or unset in its artifact silently inherits its value from an option in another artifact, according to the technology's inheritance or fallback rules.
- **Behavioral dependency**: The values of multiple configuration options interact to influence the system's behavior.
