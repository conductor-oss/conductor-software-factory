# Platform packs

The swarm is generic: the lead picks the stack and agents use the host's tools. What each kind of system needs
from the harness is declared once per platform, in `workers/common/stacks.py`:

| Field | What the harness does with it |
|---|---|
| `markers` | Detects the pack from files in the tree (`go.mod`, `Package.swift`, `pubspec.yaml`, ...). |
| `tools` | Checks the host right after planning (`swarm_host_check`). A missing toolchain (no Xcode for an iOS app) becomes one request to an approver, and the step looks at the host every 5 s until its tools work: installing it is enough, with or without a grant. A grant that leaves a tool missing keeps the step waiting, and its progress says which probe still fails. Denied, the run builds without it and the board says so. |
| `caches` | Points the pack's caches inside the tree for every session and check run (the sandbox writes only there). |
| `hosts` | Adds the pack's package hosts to the sandbox's allowed hosts for this run only. |
| `tests` | Gives the pack's test runners the expected-duration wrappers (`common/test_budget.py`). |
| `ui` | How an acceptance check drives the app's interface. |
| `smoke`, `split` | Guidance the lead reads when it splits and plans: the default smoke check, and how to split so parallel agents never edit one file (an Xcode project is split into SwiftPM or XcodeGen modules, never one shared `project.pbxproj`). |

Packs: `web`, `node`, `jvm`, `go`, `python`, `rust`, `dotnet`, `cpp`, `ruby`, `php`, `elixir`, `ios`, `android`,
`flutter`, `react-native`, `electron`, `tauri`, `iac` (Terraform, Helm), `docker` (a Dockerfile or compose file: Docker), `data-ml`.

The judgement before planning (`common/plan_effort.py`) names the request's stacks, and the plan is given the rules of
those and of what the tree shows; the others by name, their rules in `.cc-cache/stacks.md`. The mobile rule is given
only when a mobile pack is among them. A QA run is given the tree's stacks; a product run, which chooses
them, all of them. The lead declares `stacks` in the kickoff (team runs) and the plan; the harness adds what the tree
shows and records the result in `.cc/stacks.json`.

## Mobile apps: Flutter or native

`MOBILE_FRAMEWORK` in `.env` says how a new mobile app is built: `flutter` (the default) is one Flutter app for Android
and iOS, its UI checked on an emulator and a simulator through `device flutter`; `native` is Kotlin with Jetpack
Compose for Android and Swift with SwiftUI for iOS. The product team and the build lead both read it with the packs
(`common/stacks.py` `mobile_rule`), so the roadmap and the plan agree. A request that asks for the other framework
wins, and an app that already exists keeps its stack unless the request asks to convert it. The console's settings
page shows the preference. Workers read it at start and at each reload, the console at start.

Which platform: each build and product run chooses on its form (**Mobile platform**: `ios`, `android` or `both`, the
`mobilePlatform` input); left alone it is `MOBILE_PLATFORM` in `.env`, `ios` by default, never both by default, because
every platform doubles the builds and the device checks. The product team and the lead plan and check only the chosen
platform. A platform an existing app already supports stays supported. "Build every remaining step" carries the
choice from step to step.

## JVM dependencies (Gradle, Maven)

Inside the agent sandbox Java cannot download: the sandbox reaches the network only through a proxy set in
environment variables, and the JVM does not read them. So a JVM project's plugins and libraries are fetched on the
host, by the same host service as the device jobs below:

```
.cc-cache/bin/deps gradle [--dir android-app] [:app:assembleDebug :app:test ...]   # default task: dependencies
.cc-cache/bin/deps maven [--dir server]                                            # dependency:go-offline
```

It runs the named Gradle tasks (task names only, never a shell line; the project's `gradlew` through `sh`, else the
host's `gradle`) or Maven's `dependency:go-offline` (`mvnw`, else `mvn`) in that folder, with the tree's own caches
(`.cc-cache/gradle`, `.cc-cache/m2`, the ones every session and check uses), so builds afterwards run `--offline`
(Maven `-o`). Agents run it again after adding a dependency; they never ask for network access for Gradle or Maven.
A fetch has no time limit, only the progress rule: no output and next to no CPU for 300 s stops it. Run 17091962's
Android app never compiled in three rounds before this: its cache held only an earlier spike's artifacts.

## App UI checks on a device

The sandbox cannot boot an iOS simulator, start an Android emulator or open an Electron window, so these run as a
host service, like the browser (`common/device_service.py`). A session or check calls:

```
.cc-cache/bin/device ios --scheme App [--project App.xcodeproj | --workspace App.xcworkspace] [--only-testing T]
.cc-cache/bin/device android [--dir android] [--module app] [--avd NAME]
.cc-cache/bin/device flutter --platform ios|android [--dir app] [--target integration_test/app_test.dart]
.cc-cache/bin/device electron .cc/checks/<name>.mjs [--main main.js]
```

Each job gets a device to itself, runs one fixed command built by the service (never a shell line), and hands the
device back. Simulators and emulators are WARM: booted once and handed from job to job, wiped in between (every app
a job installed removed; on iOS its privacy grants and keychain reset too), and thrown away when they cannot be
wiped. A fresh simulator took 101 s to boot, longer than most of the tests it ran. At most `DEVICES_AT_ONCE` jobs
use devices at once per platform (one per six cores, at least 1, at most 4: 3 on an 18-core machine); the others wait for a free one,
and the client prints a line a minute while it waits, so the check running it is not taken for stalled. A
replaced service throws its warm devices away when its last job ends; a new one removes those a service that is
gone left behind. An Electron job still gets a new process.
The service accepts jobs only with this host's token and only for a harness tree, and paths must stay inside
that tree. It starts only for runs whose packs need it.

Proven on this host: detection, tool checks, caches, hosts, the service's token and tree checks, and the
Electron and iOS jobs' messages when the tool is missing. Not yet run end to end: the iOS driver (needs Xcode
and a simulator runtime), the Android driver (needs the Android SDK, emulator and a virtual device) and the
Electron driver against a real app (needs `npm install electron` in the tree).

## Flutter

- **Detection:** `pubspec.yaml` with a `flutter` dependency. The host needs the Flutter SDK. For Android it also
  needs the Android SDK, named by `ANDROID_SDK_ROOT` in `.env`: every harness command then gets its `adb` and
  emulator on the PATH. For iOS it needs Xcode with a simulator runtime.
- **UI checks on a phone:** `.cc-cache/bin/device flutter --platform android|ios [--target integration_test/…]`. Each
  job gets an emulator or simulator of its own, runs `flutter test <target> -d <device>`, then removes the device.
- **The web build** is how QA's browser suites and the deploy see the app:
  - the deploy recipe `flutter` runs `flutter build web` in `ghcr.io/cirruslabs/flutter:<version>`, using the
    version the app pins in `.flutter-version` or `.fvmrc`, and serves the result with nginx;
  - QA tests switch on Flutter's semantics tree first, because the app draws on a canvas.
- **The product's design:** in a Flutter app, `design-matches-product` reads Dart. The mocks' tokens become
  constants (`--teal-weak` is `tealWeak = Color(0xFFDEF2ED)`, `--radius: 12px` is `radius = 12.0`), and a Material
  palette colour (`Colors.blue`) counts as off-design.

