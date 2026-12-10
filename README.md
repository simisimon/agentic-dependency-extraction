# Agentic Dependency Extraction

## Knowledge graph (Neo4j)

The technologies (`data/technologies`) and the verified dependencies (`data/dependencies/dependencies_ontology.json`) are loaded into Neo4j. An LLM agent traverses the graph to find concrete dependency instances in a project.

### Setup

```bash
docker compose -f neo4j.compose.yml up -d
pip install -r requirements.txt
python -m src.kg.load --dry-run   # build only, print summary and unresolved options
python -m src.kg.load --reset     # (re)load; --reset keeps extracted project instances
```

The browser UI runs at http://localhost:7474.

| Environment variable | Default |
|---|---|
| `NEO4J_URI` | `bolt://localhost:7687` |
| `NEO4J_USER` | `neo4j` |
| `NEO4J_PASSWORD` | `password` |

### Knowledge layer

```cypher
(:Technology {name, version, description})

(:Artifact {uid, name, filePatterns, format, formats})-[:OF]->(:Technology)

(:Option {uid, technology, name, defaultValue, catalog, concrete, wildcard})
  -[:OF]->(:Technology)
  -[:APPEARS_IN]->(:Artifact)
  -[:INSTANCE_OF]->(:Option)         // only concrete keys, see below

(:Dependency:ValueRelationship|Override|ControlDependency|BehavioralDependency
  {id, kind, definition, scope, relation, operation, directed, rationale, references, verified})
  -[:SOURCE {role, position}]->(:Option)
  -[:TARGET {role, position}]->(:Option)
```

- `directed` is `false` for `equal`, `not_equal` and `BehavioralDependency`.
- `role` names the side: `lesser`/`greater`, `part`/`whole`, `provider`/`consumer`, `overriding`/`overridden`, `controller`/`controlled`, or `member` for undirected dependencies.

### Options missing from the catalog

Dependencies only use concrete options. Some of them are concrete keys that the technology catalogs list only as a wildcard, e.g. `ENV.JAVA_TOOL_OPTIONS` under `ENV.*`. The import adds these as their own options and leaves the data files unchanged:

```cypher
(:Option {name: "ENV.JAVA_TOOL_OPTIONS", concrete: true})-[:INSTANCE_OF]->(:Option {name: "ENV.*"})
```

Any other option that is missing from the catalog, such as a group path like `ENV`, stops the import with an error.

### Project instances (written by the agent)

```cypher
(:Project {name})

(:File {project, path})-[:IN_PROJECT]->(:Project)

(:OptionValue {project, file, key, value, line})
  -[:INSTANCE_OF]->(:Option)
  -[:IN_FILE]->(:File)

(:DependencyInstance {uid, holds, explanation})
  -[:INSTANCE_OF]->(:Dependency)
  -[:INVOLVES]->(:OptionValue)
  -[:IN_PROJECT]->(:Project)
```

### Agent tools

The tools are implemented in [`src/kg/tools.py`](src/kg/tools.py). Their tool specs are in `TOOL_SPECS`.

| Tool | Purpose |
|---|---|
| `detect_technologies(files)` | Match project files against the artifact file patterns. |
| `candidate_dependencies(technologies, scope=None)` | Dependencies whose options all belong to these technologies. |
| `dependency_details(dependency_id)` | Options with side, role, artifact, default value and, for concrete keys, the wildcard option. |
| `option_details(technology, name)` | Wildcard (for concrete keys), concrete keys (for wildcard options) and dependencies of an option. |
| `search_options(technology, text)` | Find options by name. |
| `record_dependency_instance(project, dependency_id, values, holds, explanation)` | Store a concrete dependency instance with its evidence. |

A typical traversal runs `detect_technologies`, then `candidate_dependencies`, then `dependency_details` for each candidate. The agent then looks up the values in the project files and finishes with `record_dependency_instance`.
