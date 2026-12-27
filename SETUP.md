# Set up the factory and Docker

Start with a trusted macOS or Linux account. Run these commands in the factory checkout
on **the machine that will run the workers**, using the same account and terminal.

```bash
./doctor.sh
```

The default checks use your current environment. They do not source settings, install tools,
start services, pull images or run a build. Choose a stricter check when needed.

| Command | When to use it |
| --- | --- |
| `./doctor.sh` | First launch with SQLite. Docker is optional. |
| `./doctor.sh --docker` | A project uses containers, Compose or Testcontainers. Requires all three Docker checks. |
| `./doctor.sh --configured` | Check the settings used by `run.sh`. This initializes the factory home and sources its trusted Bash file. |
| `./doctor.sh --configured --docker` | Check a configured worker before starting a container build. |

**FAIL** means a required tool is missing or failed its probe. **WARN** concerns an optional tool.
**SKIP** means a prerequisite is missing. **OK** means the command answered. **FOUND** checks the
executable path only, so project wrappers and SDK managers can choose versions later. Exit status
is 0 when required checks pass, 1 on failure and 2 for unknown options. Paths can contain your user
name. Redact them before sharing output.

## Install the launch tools

| Tool | What needs to work |
| --- | --- |
| Bash, Git, Make, curl, jq | Available on PATH in the worker shell. Install Xcode Command Line Tools on macOS or your distribution's build tools on Linux. |
| uv | `uv --version`. The launcher provisions Python 3.13 for the console and workers. A different system Python is fine. |
| Node.js and npm | Use a current LTS release. Install the Conductor CLI with the active npm. |
| Conductor CLI | `conductor --version`. Required even if the server is remote. |
| Java | `java -version` shows 25 or newer to start the local Java server. A remote server or the Compose backend supplies its own runtime. |

On macOS with Homebrew, install the prerequisites and put the JDK first.

```bash
brew install git make curl jq uv node openjdk@25
export JAVA_HOME="$(brew --prefix openjdk@25)/libexec/openjdk.jdk/Contents/Home"
export PATH="$JAVA_HOME/bin:$PATH"
```

On Debian or Ubuntu, start with `sudo apt install bash git build-essential curl jq`.
Install [uv](https://docs.astral.sh/uv/getting-started/installation/),
[Node.js with npm](https://nodejs.org/en/download) and a JDK 25+ for your platform.
Set `JAVA_HOME` to the JDK directory and prepend `$JAVA_HOME/bin` to PATH.

On either platform, install the CLI and confirm which binaries win.

```bash
npm install -g @conductor-oss/conductor-cli
export PATH="$(npm prefix -g)/bin:$HOME/.local/bin:$PATH"
type -a java node npm conductor uv git
./doctor.sh
```

If you use nvm, select the Node version **before** installing the CLI. Switching versions
can change npm's global bin directory. Keep the exports in your shell startup file or service
configuration. A service, IDE or remote worker can inherit a different PATH from your terminal.
After changing it, start the next fleet from that environment once active runs have finished.

## Docker on the worker

SQLite needs no containers. `CONDUCTOR_BACKEND=postgres` uses Docker Compose to start a local
Conductor server. Separately, `FACTORY_STORAGE=postgres` selects the factory database.
Without an existing DSN, that mode needs local PostgreSQL, `psql` and `createdb`.
The doctor checks client availability only.

1. Start Docker Desktop on macOS or the Docker engine on Linux. Install the Compose plugin.
   CSF and the doctor use Docker from PATH first, then check `~/.docker/bin/docker`.
   To use that fallback in your own shell too, run `export PATH="$PATH:$HOME/.docker/bin"`.
2. Check each layer from the worker terminal.

```bash
type -a docker
docker context show
docker info --format '{{.ServerVersion}}'
docker compose version
./doctor.sh --docker
```

| Symptom | Next step |
| --- | --- |
| Missing CLI | Put the directory containing the Docker executable on PATH. A running Desktop app alone does not put it there. |
| CLI works, engine fails | Run `docker info` for the original error. Compare `docker context ls` with the intended engine. Check for an inherited `DOCKER_CONTEXT` or `DOCKER_HOST` before changing contexts. |
| Permission denied | Check that the worker account can access the intended engine. Use the account's rootless context where applicable. Avoid world-writable sockets or running the factory as root. |
| Compose fails | Install the plugin that provides `docker compose`. The standalone `docker-compose` command alone will not satisfy the launcher. |
| Doctor passes, agent reports no socket | Check the run's selected worker. The sandbox restricts direct socket access. Use the factory's `docker` command or `with-docker <command>` for a trusted test process that needs the engine. |

The doctor uses the worker's host probe, `docker info`. A successful response does not verify
image pulls, project builds, mounts, or sandbox execution. The factory can execute Docker commands
outside the agent sandbox. Only run trusted repositories and review commands before granting access.

## Match the project

Check the repository's own version files and wrappers before adding global tools.

| Project | Look for |
| --- | --- |
| Python | `python3`, `uv` and the project's own environment |
| Node or web | `node`, `npm`, and the lockfile's package manager, such as pnpm or Yarn |
| JVM | A project-compatible JDK and `./gradlew` or `./mvnw`. The project's Java version can differ from Conductor's. |
| Go, Rust, .NET, Ruby or Flutter | `go`, `rustc` and `cargo`, `dotnet`, `ruby` and `bundle`, or `flutter` respectively |
| Repository hosting and models | Install the CLI needed by your provider. Use `make auth` for model configuration and `gh auth status` for GitHub. The doctor does not verify credentials. |

## Verify the running stack

Start `./run.sh`. Wait for the worker name, then run `make smoke` in a second terminal with the
same settings. Look for **COMPLETED** and an execution ID. This checks a real worker without a
model call. Continue with the [quickstart](https://github.com/conductor-oss/conductor-software-factory/blob/main/docs/quickstart.md)
to connect a provider. Keep the console and Conductor on loopback.
