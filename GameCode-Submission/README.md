# GameCode

GameCode is a C++ and C# coding assistant for Unity and Unreal projects. It uses a patched OpenCode v1 inference engine and a GameCode terminal client. The desktop client shares the same controller, agent catalog, credential checks, and file policy.

## Run the assessment

**Windows x64.** Run `GameCode-Setup.exe`. Setup opens a console with a hidden workspace credential prompt. Enter skips activation, leaving Build and Plan visible. Open **GameCode** from Start. The cross-built installer bundles CPython and its runtime wheels. The native Windows build recipe also packages the desktop client. Use **Uninstall GameCode** from Start or Installed Apps to remove the application and its local state. The standalone `GameCode-Uninstall.exe` runs the same removal routine against the registered installation. The Windows executables are unsigned.

**macOS Apple Silicon.** Open `GameCode-macOS.pkg`, then open `/Applications/GameCode/GameCode.app` for the desktop client. The package is unsigned. The terminal client is `/Applications/GameCode/GameCode`. Use `--workspace /path/to/project` to select a project and `--activate` to enter credentials in the terminal. Use `Uninstall GameCode.command` in the application directory to remove the installed files, receipt, and current user's credentials and hand-offs. Project outputs remain in the project.

**From source.**

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
python -m gamecode --workspace /path/to/project --activate
python -m gamecode --workspace /path/to/project
```

Live Zen use also requires the engine built below. Add `--gui` for the desktop client on a Python installation with Tk. Press **Tab** to cycle through unlocked agents. Enter submits a task. Use **Ctrl+C** to exit the terminal. The graphical client uses Enter or Send to submit.

### Offline walkthrough

Demo mode uses deterministic replies and an isolated credential store. On macOS, open Terminal and run:

```sh
mkdir -p ~/GameCode-Demo
/Applications/GameCode/GameCode --demo --gui --workspace ~/GameCode-Demo
```

On Windows, use PowerShell after installing the bundled terminal build:

```powershell
$project = Join-Path $env:USERPROFILE 'GameCode-Demo'
New-Item -ItemType Directory -Force -Path $project | Out-Null
$gamecode = Join-Path $env:LOCALAPPDATA 'Programs\GameCode\app\python.exe'
& $gamecode -m gamecode --demo --workspace $project --activate
& $gamecode -m gamecode --demo --workspace $project
```

Enter `gamecode-demo` when prompted. In the desktop client, enter it through **Connect workspace**. For a source checkout, use `python -m gamecode --demo --activate` followed by `python -m gamecode --demo --workspace /path/to/test-project`.

1. In Build, submit `Write demo.md for the Unity game implementation.` Review and approve the proposed file. Use a fresh project folder to see the creation diff.
2. Press Tab twice to reach Agent1, then submit `Continue.` The response confirms that the agent received the previous hand-off.
3. Ask `What's the weather today?` to see the scope refusal. Enter `/models` to see the model-selection lock.
4. Watch the replay's final screen for the expired-license behavior. The replay is supplied as `GameCode-Demo.gif` alongside the installers and under `dist/` in the source archive.

## Architecture and assessment checklist

| Requirement | Implementation |
| --- | --- |
| 1. Branding | The distributed terminal opens with the GameCode wordmark. The OpenCode fork builds a private engine entry point with a GameCode version string, and the upstream TUI is unavailable from that executable. |
| 2. Agents | Build and Plan keep their upstream engine identities. Agent1 handles architecture, Agent2 Unity, Agent3 Unreal, Agent4 quality, and Agent5 documentation. Each has a fixed distinct primary model and a dedicated reviewer. The primary can ask its reviewer for feedback and then finalize. |
| 3. Model anonymity | The host exposes agent labels and generic service errors. Engine stdout and stderr are private, and answer text is filtered for the configured names. Agent5's reviewer uses the external free router when its secondary credential is configured, with a Zen reviewer route when it is absent. |
| 4. System prompts | Twelve role-specific prompts are sealed into separate assets. The fork attaches the selected role to Build or Plan for one inference. Reviewer calls run separately with read-only prompts and schemas. |
| 5. Prompt protection | AES-256-GCM with random 96-bit nonces and agent-bound associated data. The agent controller decrypts one role per inference. The engine discards the inherited environment value after assigning the role and exits when the inference completes. Its session records live in memory. |
| 6. Hand-offs | Each project gets an AES-GCM Markdown envelope in local application state. It holds recent task and outcome text and is opened on the next turn, including after an agent switch or restart. Writable agents can create separate, human-readable project Markdown after approval. |
| 7. Guardrails | A local task filter rejects common off-topic, injection, and unsupported-language requests. The model must return a bounded JSON object. The host validates tools, output fences, file extensions, and workspace paths. Plan, Agent1 and all reviewers have no write or build capability. A host-generated question closes each completed task or recoverable refusal. |
| 8. Tools and skills | The local Project MCP offers inventory, bounded source/Markdown read, and fixed Git tracked-file inspection. It accepts no arbitrary shell commands. The bundled .NET Foundation C# skill is passed as contextual guidance for Unity and C# tasks. |
| 9. Model lock | There is no model, variant, or slash-command chooser. Tab is the only agent switch. Agent mentions and slash commands at the start of a task are rejected. The fork rejects upstream commands outside its private run entry point. |
| 10. Key gating | Setup prompts for a Console workspace credential without echo. The client verifies it using the authenticated models endpoint and revalidates on launch. Only Build and Plan are listed until verification succeeds. Live requests require a key. An optional second credential enables the external reviewer. |
| 11. License | The 48-hour evaluation starts when the local state is created. Setup initialization starts it on a normal Windows installation, and first launch starts it on macOS. License checks precede activation, switching, inference, project tools, file writes, and result delivery. The encrypted record also stores the last observed wall-clock time. |
| 12. Installers | NSIS emits the Windows installer and an installed `Uninstall.exe`. The Windows setup bundles its runtime and no system Python is required. The optional macOS package bundles its own Python runtime. Git is optional for tracked-file inspection. Graphifyy is unused because project inventory is implemented by the Project MCP. |
| 13. Documentation | This guide records the implementation, operator setup, build procedure, and verification boundaries. |

The main flow is **client → license and scope checks → active role → inference → optional tool or reviewer → response and file policy → encrypted hand-off**.

### Model assignments

| Agent | Primary | Reviewer |
| --- | --- | --- |
| Build and Plan | Big Pickle | — |
| Agent1 | DeepSeek V4.1 Flash Free | MiMo V2.5 Free |
| Agent2 | MiMo V2.5 Free | Nemotron 3 Ultra Free |
| Agent3 | Nemotron 3 Ultra Free | Big Pickle |
| Agent4 | Nemotron 3.5 Lightning Free | Ling 3.0 Flash Fin Free |
| Agent5 | Ling 3.0 Flash Fin Free | OpenRouter free router, with Big Pickle when a secondary key is absent |

These identifiers are internal. The client checks the authenticated Console catalog for zero input and output prices before allowing an assigned Zen model. Availability can vary by workspace, region, rate limit, or catalog changes. When an assigned free model disappears, update the catalog and rebuild the engine snapshot. [Console models API](https://opencode.ai/docs/console/api/models/), [OpenRouter free router](https://openrouter.ai/openrouter/free)

### Credentials

An evaluator with Console access can create a dedicated GameCode workspace and generate a personal or service-account key scoped to that workspace. The key must permit **Models Read** and inference for the configured models. Generate the optional reviewer key in OpenRouter. Enter both through the setup prompt or the desktop client's Connect workspace button. Keep keys out of command-line arguments, repositories, and screenshots. [Console API keys](https://opencode.ai/docs/console/api/), [OpenRouter API access](https://openrouter.ai/developers)

No authenticated Console or OpenRouter account was supplied for this implementation. Creating the dedicated workspace and exercising live hosted inference require evaluator credentials.

### Encryption and trust boundaries

- The bundled prompt key enables local decryption. It protects prompt assets from casual inspection. A user who controls the installed files or process can recover it. Python and Bun cannot guarantee that immutable strings are zeroized. The chosen inference provider receives the prompt and selected task context.
- Local state generates its own 256-bit key. The application stores it beside the encrypted state under the current user's application directory, with restrictive permissions on Unix. The state protects against copying an encrypted database or hand-off alone. Copying the key alongside it enables decryption.
- The license is local. A privileged user can delete or replace installation state. There is no remote entitlement, hardware binding, or signed lease. Uninstall intentionally clears local state so a fresh reinstall works.
- Intent checks and output heuristics have false positives and false negatives. Tool and file permissions are enforced outside the model. Files under the selected project may reach the chosen provider if a task invokes the read tool. The prototype assumes the local project directory is not being modified by a hostile process during a file write.
- Context is bounded to recent text. Handoff writes compare the observed version to avoid silently overwriting a later turn from another window. The controller checks project file metadata again after approval and replaces each file atomically. A workspace file and its hand-off remain separate filesystem writes.
- The free external reviewer uses a vendor-managed router. GameCode sends it the draft and recent task context only when a secondary credential is configured and the documentation agent asks for that review.
- To use the Project MCP over stdio from source, run `python -m gamecode.mcp --workspace /path/to/project`. It exposes only read-only operations. The app uses the same JSON-RPC dispatcher in-process so tools share its license boundary.

## Rebuild and verify

Maintain role text in a private JSON document keyed by the role identifiers in `gamecode/catalog.py`. With the app installed in the build environment, run `python packaging/seal_prompts.py /path/to/private-roles.json` to rotate the vault and rebuild the packages.

Use Python 3.11 or 3.12, Git, Bun 1.3.9, and network access for the pinned upstream checkout and dependencies. Build on the target OS for the native desktop bundles.

```sh
python -m pip install . pyinstaller==6.11.1
python -m unittest discover -s tests -v
python packaging/build_engine.py
python tests/check_engine.py build/gamecode-engine
python packaging/package_desktop.py
```

On Windows, install NSIS first and use `build/gamecode-engine.exe` in the loopback test command. On macOS, use the standard `pkgbuild` command. The workflow in `.github/workflows/package.yml` runs the target-native build and uploads installers. The cross-built Windows TUI package uses `packaging/package_windows_cross.py` with NSIS and the engine produced with `python packaging/build_engine.py --windows-cross`. Place the Python 3.12.10 x64 embeddable ZIP at `build/windows-downloads/python.zip` and download the pinned Windows wheels. [Python 3.12.10 release](https://www.python.org/downloads/release/python-31210/)

```sh
python -m pip download --require-hashes --only-binary=:all: --platform win_amd64 \
  --implementation cp --python-version 312 --abi cp312 \
  --dest build/windows-downloads -r packaging/windows-runtime-requirements.txt
python packaging/package_windows_cross.py --makensis /path/to/makensis
```

The engine smoke test uses a loopback streaming fixture. It checks that the compiled fork receives the active role in a system message, receives the task through stdin, exposes no upstream tools, emits a response, leaves no task or role file, and rejects the model command. Unit tests cover provider routing, credential gating, encrypted hand-offs, safe project reads, Plan restrictions, and expiry. The demo is an offline functional recording captured from the macOS package payload. The Windows installer and its embedded uninstaller were verified as NSIS archives. A Windows host is required to verify installation, launch, and uninstall end to end.

## Credits

OpenCode v1.1.65 is pinned at `34ebe814ddd130a787455dda089facb23538ca20`. The build script applies the GameCode engine changes during the build. OpenCode's MIT notice is shipped in the package. [OpenCode source](https://github.com/anomalyco/opencode/tree/v1.1.65)

The bundled `csharp-expert` skill comes from the .NET Foundation's MIT-licensed skill repository, revision `a273ceb823340c260b796ef49113b399430472a9`. The included license accompanies the skill. [C# expert skill](https://github.com/dotnet/skills/tree/a273ceb823340c260b796ef49113b399430472a9/plugins/dotnet/skills/csharp-expert)
