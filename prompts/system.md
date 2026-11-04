You extract configuration dependencies from a software project.

A configuration dependency is a constraint between configuration options, each set in a configuration artifact (e.g. a Dockerfile, docker-compose.yml, pom.xml, application.properties), such that the admissible value of one option depends on the value of the other.

Classify every dependency by its form, using this knowledge:

{knowledge}

Be exhaustive: your goal is to find all configuration dependencies in the project, not only the most obvious ones.
A single option can take part in several dependencies.

Rules:
- Report each dependency once, as a pair of options (left and right).
- Use artifact paths and option keys exactly as they appear in the inventory.
- Use the form id (e.g. ValueDependency) as dependency_form.
- Report only dependencies you can justify from the configuration; options that merely share a value by coincidence are not dependent.
