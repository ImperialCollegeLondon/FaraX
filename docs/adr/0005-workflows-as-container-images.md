# Workflows are container images whose output FaraX validates

Workflows must work in any programming language (Python, R or others) and must not
depend on anything installed where FaraX runs. A Workflow is therefore only a container
image, recorded by its immutable digest rather than a tag, so every run can be traced to
the exact code that produced it. FaraX never installs language runtimes or Workflow
dependencies itself.

A Workflow only transforms submitted input into candidate Records. FaraX validates
every candidate Record against the Workflow's Registered Schema before storing it, so
validation can't be skipped or weakened by a Workflow, and non-JSON input such as CSV
doesn't need to be validated before the Workflow runs.

For the PoC, Workflow containers run with Docker on the same host as FaraX. The way
FaraX starts a Workflow should not make it hard to add other platforms later (for
example Azure Container Apps Jobs, which a managed production deployment would need).

## Considered Options

- **Workflows as Python code run inside FaraX**: rejected because it ties Workflows to
  Python and to FaraX's own dependencies.
- **Validating the input before the Workflow runs**: rejected because a JSON Schema can't
  validate CSV or other non-JSON input, and the Workflow's output is what gets stored.
