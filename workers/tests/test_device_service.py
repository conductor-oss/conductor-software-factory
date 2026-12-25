"""The device service's jobs (common/device_service.py), with the host's commands faked: which device a job gets, what
runs on it, and that the device is removed whatever happens. A device run is proven live, on a host with the toolchains."""
import json
import os

from common import device_service as ds


class Done:
    def __init__(self, code=0, stdout="", stderr=""):
        self.code, self.stdout, self.stderr = code, stdout, stderr


class Ran:
    def __init__(self, code=0):
        self.exit_code, self.stdout, self.stderr = code, "ok", ""


def _tree(tmp_path):
    (tmp_path / ".cc-cache").mkdir(exist_ok=True)
    (tmp_path / "integration_test").mkdir(exist_ok=True)
    (tmp_path / "pubspec.yaml").write_text("name: app\n")
    return str(tmp_path)


def test_a_simulator_is_booted_once_wiped_between_jobs_and_thrown_away_when_it_cannot_be_wiped(monkeypatch, tmp_path):
    """A fresh simulator took 101 s to boot, longer than most of the tests it ran: jobs now share warm ones."""
    calls, ran = [], []
    # The runtime runs the iPhone 16 and 11, not the 6s Plus that ends the full list (iOS 26.5: "Incompatible device").
    listing = {"runtimes": [{"isAvailable": True, "platform": "iOS", "identifier": "rt", "name": "iOS 26.5",
                             "supportedDeviceTypes": [{"identifier": "dt16"}, {"identifier": "dt11"}]}],
               "devicetypes": [{"name": "iPhone 16", "identifier": "dt16", "minRuntimeVersion": 1179648},
                               {"name": "iPhone 11", "identifier": "dt11", "minRuntimeVersion": 851968},
                               {"name": "iPhone 6s Plus", "identifier": "dt6", "minRuntimeVersion": 589824}],
               "devices": {"rt": [{"udid": "UDID-1", "state": "Booted"}]}}
    wipe_fails = []

    def cmd(argv):
        calls.append(argv)
        if argv[:3] == ["xcrun", "simctl", "list"]:
            return Done(stdout=json.dumps(listing))
        if argv[:3] == ["xcrun", "simctl", "create"]:
            return Done(stdout="UDID-1\n")
        if argv[:3] == ["xcrun", "simctl", "keychain"] and wipe_fails:
            return Done(code=1)
        return Done()
    monkeypatch.setattr(ds, "_cmd", cmd)
    monkeypatch.setattr(ds, "_WARM", {})
    monkeypatch.setattr(ds, "_simulator_user_apps", lambda udid: [])
    monkeypatch.setattr(ds, "_run", lambda argv, tree, env, s: (ran.append(argv), Ran())[1])
    monkeypatch.setattr(ds.shutil, "which", lambda name: "/bin/flutter" if name == "flutter" else None)
    job = ["--platform", "ios", "--target", "integration_test/app_test.dart"]
    assert ds._flutter(_tree(tmp_path), job, {})[0] == 0
    assert ran == [["/bin/flutter", "test", "integration_test/app_test.dart", "-d", "UDID-1"]]
    assert next(c for c in calls if c[:3] == ["xcrun", "simctl", "create"])[4:] == ["dt16", "rt"]
    assert ["xcrun", "simctl", "bootstatus", "UDID-1", "-b"] in calls  # flutter sees only a booted simulator
    assert ["xcrun", "simctl", "privacy", "UDID-1", "reset", "all"] in calls  # wiped, not deleted
    assert ["xcrun", "simctl", "delete", "UDID-1"] not in calls
    calls.clear()
    assert ds._flutter(_tree(tmp_path), job, {})[0] == 0  # the next job gets the warm one: nothing created or booted
    assert not any(c[:3] in (["xcrun", "simctl", "create"], ["xcrun", "simctl", "bootstatus"]) for c in calls)
    wipe_fails.append(True)
    ds._flutter(_tree(tmp_path), job, {})
    assert ["xcrun", "simctl", "delete", "UDID-1"] in calls  # one that cannot be wiped is thrown away
    assert ds._WARM.get(("ios", "dt16", "rt")) == []


def test_a_flutter_job_says_what_the_host_lacks_and_stays_inside_the_tree(monkeypatch, tmp_path):
    monkeypatch.setattr(ds.shutil, "which", lambda name: None)
    assert "no Flutter SDK" in ds._flutter(_tree(tmp_path), ["--platform", "android"], {})[2]
    monkeypatch.setattr(ds.shutil, "which", lambda name: "/bin/flutter")
    monkeypatch.setattr(ds, "_cmd", lambda argv: Done(stdout=""))  # no virtual device listed
    assert "no Android virtual device" in ds._flutter(_tree(tmp_path), ["--platform", "android"], {})[2]
    assert ds._flutter(_tree(tmp_path), ["--platform", "web"], {})[0] == 2
    try:
        ds._flutter(_tree(tmp_path), ["--platform", "ios", "--target", "../../etc"], {})
        assert False, "a target outside the tree must be refused"
    except ValueError:
        pass


def test_a_flutter_tree_gets_its_own_clone_of_the_sdk_first_on_the_path(tmp_path, monkeypatch):
    """The Flutter SDK writes its own cache on every command; the sandbox lets a session write only in its tree."""
    from common import stacks
    sdk = tmp_path / "sdk"
    (sdk / "bin").mkdir(parents=True)
    (sdk / "bin" / "flutter").write_text("#!/bin/sh\n")
    import shutil
    real_which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name, **k: str(sdk / "bin" / "flutter") if name == "flutter"
                        else real_which(name, **k))
    cache = tmp_path / "tree" / ".cc-cache"
    assert stacks.tree_bins(str(cache), ["node"]) == []
    got = stacks.tree_bins(str(cache), ["flutter"])
    assert got == [str(cache / "flutter-sdk" / "bin")] and (cache / "flutter-sdk" / "bin" / "flutter").is_file()
    assert stacks.tree_bins(str(cache), ["flutter"]) == got  # once per tree


def test_a_service_started_with_other_settings_is_replaced_and_the_old_one_leaves_once_idle(monkeypatch, tmp_path):
    """Run f492707f: a service started without ANDROID_SDK_ROOT served every later run, and the Android check failed
    four rounds with "No such file or directory: 'emulator'"."""
    import json
    import os
    import time
    home = tmp_path / "devices"
    monkeypatch.setenv("CONDUCTOR_DEVICE_HOME", str(home))
    monkeypatch.setattr(ds, "HOME", str(home))
    monkeypatch.setattr(ds, "STATE", str(home / "server.json"))
    tree = tmp_path / "tree"
    (tree / ".cc-cache").mkdir(parents=True)
    monkeypatch.delenv("ANDROID_SDK_ROOT", raising=False)
    first = ds.ensure(str(tree), ["flutter"])
    old = json.load(open(home / "server.json"))
    try:
        assert first and ds.ensure(str(tree), ["flutter"]) == first  # same settings: the same service
        monkeypatch.setenv("ANDROID_SDK_ROOT", str(tmp_path / "sdk"))
        second = ds.ensure(str(tree), ["flutter"])
        new = json.load(open(home / "server.json"))
        assert second != first and new["pid"] != old["pid"] and new["signature"] == ds.signature()
        for _ in range(150):  # the replaced service looks every RETIRE_CHECK_S
            try:
                os.kill(old["pid"], 0)
            except OSError:
                break
            time.sleep(0.2)
        else:
            raise AssertionError("the replaced service is still running")
    finally:
        for pid in (old["pid"], json.load(open(home / "server.json"))["pid"]):
            try:
                os.kill(pid, 15)
            except OSError:
                pass


def test_an_android_project_in_a_folder_of_the_tree_is_run_there_and_a_missing_one_boots_nothing(monkeypatch, tmp_path):
    """Run 17091962 kept its Android project in android/: every job booted an emulator, then failed on <tree>/gradlew."""
    import contextlib
    tree = _tree(tmp_path)
    booted, ran = [], []

    @contextlib.contextmanager
    def emulator(args):
        booted.append(args)
        yield "emulator-5554"
    monkeypatch.setattr(ds, "_android_emulator", emulator)
    monkeypatch.setattr(ds, "_run", lambda argv, cwd, env, s: (ran.append((argv, cwd)), Ran())[1])
    code, _, err = ds._android(tree, ["--module", "app"], {})
    assert code == 1 and "--dir" in err and booted == [] and ran == []  # said at once, no emulator
    (tmp_path / "android").mkdir()
    (tmp_path / "android" / "gradlew").write_text("#!/bin/sh\n")
    code, _, _ = ds._android(tree, ["--dir", "android", "--module", "app"], {})
    assert code == 0 and ran == [(["/bin/sh", os.path.join(tree, "android", "gradlew"), ":app:connectedDebugAndroidTest"],
                                  os.path.join(tree, "android"))]
    import pytest
    with pytest.raises(ValueError):  # a folder outside the tree: the service answers it as a refused job (handle)
        ds._android(tree, ["--dir", "../elsewhere"], {})


def test_a_jvm_project_s_dependencies_are_fetched_on_the_host_into_the_tree_s_own_caches(monkeypatch, tmp_path):
    """Run 17091962's Android app never compiled in three rounds: the sandbox's JVM cannot download, so its Gradle
    cache held only a spike's artifacts."""
    monkeypatch.setenv('HOME', str(tmp_path / 'worker-home'))
    monkeypatch.delenv('GRADLE_USER_HOME', raising=False)
    tree = _tree(tmp_path)
    ran = []
    monkeypatch.setattr(ds, "_fetch", lambda argv, cwd, env: (ran.append((argv, cwd, env.get("GRADLE_USER_HOME"))), Ran())[1])
    (tmp_path / "android-app").mkdir()
    assert ds._gradle(tree, ["--dir", "android-app", ":app:assembleDebug"], {})[0] == 1 and ran == []  # no project there
    (tmp_path / "android-app" / "settings.gradle.kts").write_text("")
    (tmp_path / "android-app" / "gradlew").write_text("#!/bin/sh\n")
    assert ds._gradle(tree, ["--dir", "android-app", ":app:assembleDebug", ":alarmcore:test"], {})[0] == 0
    init = os.path.join(tree, ".cc-cache", "deps-resolve.gradle")
    assert ran == [(["/bin/sh", os.path.join(tree, "android-app", "gradlew"), "--init-script", init, "ccResolveDependencies",
                     ":app:assembleDebug", ":alarmcore:test", "--continue", "--no-daemon", "--console=plain"],
                    os.path.join(tree, "android-app"), os.path.join(tree, ".cc-cache", "gradle"))]
    assert "artifactView" in open(init).read()  # resolves without compiling
    assert ds._gradle(tree, ["--dir", "android-app", "build; rm -rf /"], {})[0] == 2  # tasks only, never a shell line
    (tmp_path / "server").mkdir()
    (tmp_path / "server" / "pom.xml").write_text("<project/>")
    monkeypatch.setattr(ds.shutil, "which", lambda name: "/bin/mvn" if name == "mvn" else None)
    ran.clear()
    assert ds._maven(tree, ["--dir", "server"], {})[0] == 0
    assert ran[0][0] == ["/bin/mvn", "-B", "dependency:go-offline", f"-Dmaven.repo.local={os.path.join(tree, '.cc-cache', 'm2')}"]


def test_an_emulator_is_reused_with_the_apps_a_job_installed_removed(monkeypatch, tmp_path):
    """Run 13ecebdf's measurement cold-booted three emulators at once, one per Android check (load 141 on 18 cores)."""
    calls, booted = [], []
    packages = ["package:dev.aloud.app", "package:dev.aloud.app.test"]

    def cmd(argv):
        calls.append(argv)
        if argv[-3:] == ["pm", "list", "packages"] or argv[-4:] == ["pm", "list", "packages", "-3"]:
            return Done(stdout="\n".join(packages))
        if argv[-2:] == ["getprop", "sys.boot_completed"]:
            return Done(stdout="1\n")
        return Done()
    monkeypatch.setattr(ds, "_cmd", cmd)
    monkeypatch.setattr(ds, "_WARM", {})
    monkeypatch.setattr(ds, "_new_emulator", lambda avd: (booted.append(avd), {"id": "emulator-5554", "pid": 0})[1])
    for _ in range(2):
        with ds._android_emulator(["--avd", "cc-pixel"]) as serial:
            assert serial == "emulator-5554"
    assert booted == ["cc-pixel"]  # booted once, used twice
    assert ["adb", "-s", "emulator-5554", "uninstall", "dev.aloud.app"] in calls
    assert ["adb", "-s", "emulator-5554", "uninstall", "dev.aloud.app.test"] in calls
    assert ds._WARM[("android", "cc-pixel")] == [{"id": "emulator-5554", "pid": 0}]
