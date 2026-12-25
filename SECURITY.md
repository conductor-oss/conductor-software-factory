# Security policy

## Report a vulnerability privately

[Report a vulnerability in Conductor Software Factory](https://github.com/conductor-oss/conductor-software-factory/security/advisories/new)
using GitHub's private reporting form. You can also open the repository's **Security** tab
and choose **Report a vulnerability**.

Please keep vulnerability details out of public issues, pull requests and discussions.
Use the private report for follow-up and coordinate disclosure with the maintainers.

### What to include

- The affected commit or release, operating system and component.
- Whether you used the local console, a worker, a generated app or a remote Conductor server.
- The minimum steps needed to reproduce the problem in an isolated environment using synthetic data.
- The expected behavior, actual behavior and impact. Include any required permissions or access.

Remove tokens, credentials, personal information, private repository names and internal addresses.
Avoid attaching full logs, database files or workflow exports. If a credential was exposed,
revoke or rotate it promptly and report the location without including the credential itself.

## Scope

Use this repository for issues in the factory's workflows, workers, console, integrations
and application templates. If the problem is in the underlying Conductor engine, use
[Conductor's security policy](https://github.com/conductor-oss/conductor/security/policy).

## Running the factory safely

The default local console grants administrator access to anyone who can reach it.
Keep the console and local Conductor API on loopback. Use a trusted single-user machine.
Treat repository code, prompts and build scripts as executable input. Isolate untrusted
projects from personal credentials and production resources.

Use the least privileges needed for the task. Review publication settings and spending
limits before starting a run. Keep the factory home and its settings private.
