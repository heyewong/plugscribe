import tempfile
import unittest
import importlib.util
import json
from pathlib import Path

_AUDIT_PATH = Path(__file__).parents[1] / "packaging/windows/audit_release.py"
_SPEC = importlib.util.spec_from_file_location("windows_release_audit", _AUDIT_PATH)
_MODULE = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(_MODULE)
audit = _MODULE.audit

class WindowsPackagingAuditTests(unittest.TestCase):
    def test_packaging_contracts_are_consistent(self):
        windows = Path(__file__).parents[1] / "packaging/windows"
        build = (windows / "build.ps1").read_text(encoding="utf-8")
        spec = (windows / "PlugScribeBackend.spec").read_text(encoding="utf-8")
        installer = (windows / "installer.iss").read_text(encoding="utf-8")
        shell = (windows / "PlugScribe.Shell/Program.cs").read_text(encoding="utf-8")
        self.assertIn("PlugScribeBackend.exe", shell)
        self.assertIn("AppContext.BaseDirectory", shell)
        self.assertIn("TrimEndingDirectorySeparator", shell)
        self.assertIn("shellDirectory.Parent", shell)
        self.assertIn('"backend"', shell)
        self.assertIn("PlugScribe.Shell/PlugScribe.Shell.csproj", build)
        self.assertIn("pyinstaller-dist", build)
        self.assertIn("$PyInstallerDist 'backend", build)
        self.assertIn("PlugScribeMCP.spec", build)
        self.assertIn("PlugScribeMCP", (windows / "PlugScribeMCP.spec").read_text(encoding="utf-8"))
        self.assertIn("plugscribe.mcp_server", (windows / "mcp_entry.py").read_text(encoding="utf-8"))
        self.assertIn("console=True", (windows / "PlugScribeMCP.spec").read_text(encoding="utf-8"))
        self.assertIn("$PyInstallerDist 'mcp/*'", build)
        self.assertNotIn("Join-Path $Build 'pyinstaller-work'", build)
        self.assertIn("LICENSES.txt", build)
        self.assertIn("audit_release.py') $Build", build)
        self.assertIn("windows-beta3", installer)
        self.assertIn("OutputDir=", installer)
        self.assertIn("ArchitecturesInstallIn64BitMode=x64compatible", installer)
        # The installer runs unelevated, so shortcuts must stay in per-user
        # locations; writing to the Public Desktop fails with access denied.
        self.assertIn("PrivilegesRequired=lowest", installer)
        self.assertIn("{userdesktop}", installer)
        self.assertNotIn("{commondesktop}", installer)
        self.assertNotIn("windows-backend", shell)
        self.assertIn("uv python find 3.12", build)
        self.assertIn("PLUGSCRIBE_BUILD_PYTHON", build)
        self.assertIn("npm.cmd", build)
        self.assertIn("Microsoft/dotnet/dotnet.exe", build)
        self.assertIn("Inno Setup 6/ISCC.exe", build)
        self.assertIn("MicrosoftEdgeWebView2RuntimeInstallerX64.exe", build)
        self.assertIn("MicrosoftEdgeWebView2RuntimeInstallerX64.exe", installer)
        self.assertNotIn("WebView2Bootstrapper.exe", installer)
        self.assertIn("/silent /install", installer)
        self.assertIn("CurStepChanged", installer)
        self.assertIn("ssPostInstall", installer)
        self.assertIn("WebView2Present", installer)
        self.assertIn("{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", installer)
        self.assertNotIn("F1E7E781", installer)
        self.assertIn("RegQueryStringValue", installer)
        self.assertIn("'pv'", installer)
        self.assertIn("0.0.0.0", installer)

    def test_woodpecker_dependency_contract_is_pinned(self):
        root = Path(__file__).parents[1]
        manifest = json.loads((root / "packaging/windows/dependency_manifest.json").read_text())
        self.assertEqual(set(manifest["files"]), {"ffmpeg.exe", "ffprobe.exe", "LICENSES.txt", "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"})
        self.assertTrue(all(len(value) == 64 for value in manifest["files"].values()))
        prep = (root / "packaging/windows/prepare_dependencies.ps1").read_text()
        workflow = (root / ".woodpecker/windows-test-and-package.yml").read_text()
        self.assertIn("PLUGSCRIBE_BUILD_DEPS", prep)
        self.assertIn("PLUGSCRIBE_WORK_ROOT", prep)
        self.assertIn("Get-FileHash", prep)
        self.assertIn("packaging/windows/ci.ps1", workflow)
        self.assertIn("platform: windows/amd64", workflow)
        self.assertNotIn("host:", workflow)
        self.assertIn("image: powershell", workflow)
        self.assertNotIn("credentials", workflow.lower())
        self.assertNotIn("tar", workflow.lower())
        # Publishing is a separate tag-gated step so ordinary pushes never
        # reference the protected release token; the clone uses its own
        # read-only secret.
        self.assertIn("from_secret: plugscribe_clone_token", workflow)
        self.assertIn("upload-windows-installer-to-forgejo", workflow)
        before, _, after = workflow.partition("upload-windows-installer-to-forgejo")
        self.assertNotIn("from_secret: forgejo_release_token", before)
        self.assertIn("from_secret: forgejo_release_token", after)
        self.assertIn("event: [tag]", after)
        self.assertIn("publish_forgejo_release.ps1", after)
        ci = (root / "packaging/windows/ci.ps1").read_text()
        self.assertIn("uv venv --clear --python 3.12 .ci-venv", ci)
        self.assertIn("pyinstaller==6.22.3", ci)
        self.assertIn("PLUGSCRIBE_BUILD_PYTHON", ci)
        self.assertIn("PLUGSCRIBE_BUILD_DEPS", workflow)
        self.assertIn("PLUGSCRIBE_CI_ARTIFACTS", workflow)
        self.assertIn("PLUGSCRIBE_WORK_ROOT", ci)
        self.assertIn("exit $LASTEXITCODE", workflow)
        # Staging moved out of the workflow and into the lane script, so the
        # step itself is only "run ci.ps1".
        self.assertIn("CI_PIPELINE_NUMBER", ci)
        self.assertIn("CI_COMMIT_SHA", ci)
        self.assertIn("Commit.ToLowerInvariant()", ci)
        self.assertNotIn("ConvertTo-Json", workflow)
        self.assertIn("plugin-git", workflow)
        self.assertIn("partial: false", workflow)
        self.assertIn("tags: true", workflow)
        self.assertIn("lfs: false", workflow)
        self.assertIn("packaging/windows/ci.ps1", workflow)
        ci = (root / "packaging/windows/ci.ps1").read_text()
        self.assertIn("uv venv --clear", ci)
        self.assertIn("unittest discover -s tests -p 'test_windows*.py' -v", ci)
        self.assertNotIn("unittest discover -v", ci)
        self.assertIn("Run-Checked", ci)
        build_text = (root / "packaging/windows/build.ps1").read_text()
        for marker in ("npm ci failed", "npm lint failed", "PyInstaller failed", "dotnet publish failed", "Inno Setup failed", "package audit failed"):
            self.assertIn(marker, build_text)
        for field in ("commit =", "pipeline =", "event =", "tag =", "version =", "platform = 'windows/x64'"):
            self.assertIn(field, ci)
        self.assertIn(".sha256", ci)

    def test_valid_package_passes_static_audit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "backend/runtime").mkdir(parents=True)
            (root / "backend/mcp").mkdir(parents=True)
            (root / "shell").mkdir()
            (root / "shell/PlugScribe.exe").write_bytes(b"safe")
            (root / "backend/mcp/PlugScribeMCP.exe").write_bytes(b"safe")
            for name in ("ffmpeg.exe", "ffprobe.exe", "LICENSES.txt"):
                (root / "backend/runtime" / name).write_bytes(b"safe")
            self.assertEqual(audit(root), [])

    def test_forbidden_payload_and_source_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root / "backend/mcp").mkdir(parents=True); (root / "shell").mkdir()
            (root / "shell/PlugScribe.exe").write_bytes(b"safe")
            (root / "backend/mcp/PlugScribeMCP.exe").write_bytes(b"safe")
            for name in ("ffmpeg.exe", "ffprobe.exe", "LICENSES.txt"):
                (root / "backend" / name).write_bytes(b"safe")
            (root / "backend/torch-model.py").write_text("torch", encoding="utf-8")
            errors = audit(root)
            self.assertTrue(any("forbidden" in error for error in errors))
            self.assertTrue(any("python source" in error for error in errors))

    def test_windows_pipeline_publishes_installer_on_tag(self):
        root = Path(__file__).parents[1]
        workflow = (root / ".woodpecker/windows-test-and-package.yml").read_text(encoding="utf-8")
        publisher = (root / "packaging/windows/publish_forgejo_release.ps1").read_text(encoding="utf-8")
        lane = (root / "packaging/windows/ci.ps1").read_text(encoding="utf-8")
        self.assertIn("publish_forgejo_release.ps1", workflow)
        self.assertIn("from_secret: forgejo_release_token", workflow)
        self.assertIn("CI_COMMIT_TAG", lane)
        self.assertIn("FORGEJO_RELEASE_TOKEN", publisher)
        self.assertIn("CI_COMMIT_TAG", publisher)
        self.assertIn("releases/tags", publisher)
        self.assertIn("release asset upload could not be verified", publisher)

    def test_windows_installer_manifest_is_verified_before_staging(self):
        root = Path(__file__).parents[1]
        build = (root / "packaging/windows/build.ps1").read_text(encoding="utf-8")
        ci = (root / "packaging/windows/ci.ps1").read_text(encoding="utf-8")
        # The build writes a manifest beside the installer it audited.
        self.assertIn("RELEASE_MANIFEST.json", build)
        self.assertIn("installer_sha256", build)
        self.assertIn("installer_bytes", build)
        # Staging verifies that manifest against the bytes on disk and copies it
        # with the installer, mirroring the macOS staging step.
        self.assertIn("RELEASE_MANIFEST.json", ci)
        for field in ("version", "architecture", "installer", "installer_sha256", "installer_bytes"):
            self.assertIn(field + " = @(", ci)
        self.assertIn("manifest $field is", ci)
        self.assertIn("Copy-Item $ManifestPath", ci)

    def test_windows_build_uses_the_tagged_version(self):
        root = Path(__file__).parents[1]
        ci = (root / "packaging/windows/ci.ps1").read_text(encoding="utf-8")
        build = (root / "packaging/windows/build.ps1").read_text(encoding="utf-8")
        resolver = (root / "packaging/release_version.py").read_text(encoding="utf-8")
        self.assertIn("release_version.py", ci)
        self.assertIn("release_version.py", build)
        self.assertNotIn("0.1.0-beta", ci)
        self.assertNotIn("0.1.0-beta", build)
        self.assertIn("CI_COMMIT_TAG", resolver)
        self.assertIn("build.ps1 -Version $Version", ci)
        self.assertIn("param([string]$Version", build)

if __name__ == "__main__":
    unittest.main()
