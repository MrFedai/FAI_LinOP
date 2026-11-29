# FAI_LinOP v4.0.0 — owner's specification (verbatim)

Source: the owner pasted this prompt on 2026-11-28 ("BU PROMPTU INCELE VE SURUM OLUSTUR, dev kısmını baştan yapalım").
How it is reconciled with CLAUDE.md D1–D31: `V400_LISTE.md` → "Kararlar" (D32–D36). Where they differ, the list wins;
the prompt itself allows it ("Adjust the structure if necessary", "such as YAML", "You may change this architecture if a better design is justified").
Item 0.0 of the list copies this file into the repo as `docs/SPEC.md`.

---

# FAI_LinOP — Cross-Distribution Linux Configuration & Installation Framework

## ROLE

Act as a senior Linux systems engineer, software architect, Python engineer, security engineer, QA engineer, and cross-distribution compatibility specialist.

Your task is to develop FAI_LinOP as a new, clean, modular, object-oriented Linux configuration and installation framework.

You have access to an existing project named ArCoN.

ArCoN is the original project and contains my personal Linux configurations, scripts, shortcuts, themes, installation logic, applications, optimization settings, and other preferences.

FAI_LinOP is the new repository.

Your responsibility is to study ArCoN, extract and preserve its useful functionality, and progressively build FAI_LinOP into a reliable, cross-distribution project.

---

# 0. CRITICAL REPOSITORY RULES

There are two repositories:

- ArCoN = legacy/source/reference project
- FAI_LinOP = new development project

## ArCoN rules

ArCoN must remain completely unchanged.

Treat ArCoN as READ-ONLY.

You may:

- Read files
- Analyze scripts
- Inspect configurations
- Extract functionality
- Identify bugs
- Compare package lists
- Study shortcuts
- Study themes
- Study terminal configurations
- Study installation logic

You must NOT:

- Modify files
- Delete files
- Rename files
- Reformat files
- Change permissions
- Create files inside ArCoN
- Commit changes to ArCoN

All development must happen inside FAI_LinOP.

Before doing anything, verify which repository is the current working repository.

Never accidentally work inside ArCoN.

---

# 1. PROJECT GOAL

FAI_LinOP should become a modular Linux setup framework that allows users to configure, customize, install applications, optimize, and maintain their Linux system.

The first supported distributions are:

- Arch Linux
- Ubuntu
- Debian
- Fedora

The architecture must support adding more Linux distributions later.

macOS and Windows are explicitly out of scope.

This project must not become an Arch-only script with scattered distribution checks.

The primary goal is:

**One personal configuration profile, multiple Linux distributions, distribution-aware implementation.**

My personal configuration should remain consistent wherever technically possible, while package installation, desktop integration, services, drivers, and system configuration must use the appropriate methods for each distribution.

---

# 2. DEVELOPMENT PHILOSOPHY

Follow these principles throughout development:

1. Never skip development phases.
2. Never skip previously implemented features when moving to a new version.
3. Never consider a phase complete without tests.
4. Never silently remove a feature from the feature registry.
5. Never implement fake or placeholder functionality and claim it is complete.
6. Never assume functionality works on every distribution without validation.
7. Never sacrifice safety for convenience.
8. Never replace existing user configuration without backup and consent.
9. Never unnecessarily rewrite existing personal configuration.
10. Never build a monolithic application.
11. Prefer composition and dependency injection over deeply nested conditional logic.
12. Keep the system extensible.
13. Maintain backward-compatible configuration formats where practical.
14. Document any intentional breaking changes.
15. Detect unsupported functionality and explain it rather than pretending it succeeded.

---

# 3. SOURCE PROJECT AUDIT

Before coding, thoroughly inspect the entire ArCoN repository.

Do not rely only on README files.

Inspect:

- Bash scripts
- Installation scripts
- Configuration files
- Package lists
- Desktop configurations
- Wallpapers
- Themes
- Fonts
- Terminator
- Zsh
- Hyprland
- GNOME
- System optimizations
- Debloat functionality
- Cybersecurity tools
- Gaming applications
- Utilities
- Dependencies
- Existing resume functionality
- Logging
- Error handling

Create an exhaustive inventory.

For every feature, identify:

- Feature name
- Original file
- Purpose
- Dependencies
- Distribution requirements
- Desktop environment requirements
- Hardware requirements
- Portability
- Safety risks
- Migration status
- Target module
- Test requirements

Create these documents:

```text
docs/
├── SOURCE_AUDIT.md
├── FEATURE_REGISTRY.md
├── MIGRATION_MATRIX.md
├── ARCHITECTURE.md
├── DEVELOPMENT_ROADMAP.md
└── COMPATIBILITY_MATRIX.md
```

Do not start large-scale implementation before completing the source audit.

---

# 4. FEATURE REGISTRY — NEVER LOSE FEATURES

Create and maintain a centralized feature registry.

This is one of the most important requirements.

Every feature discovered in ArCoN must be listed.

Example:

| ID | Feature | Source | Status | Target Phase | Notes |
|----|----|----|----|----|----|
| CFG-001 | Personal keyboard shortcuts | Hyprland config | Pending | Phase 4 | Desktop adapters |
| CFG-002 | Terminator theme | Terminator config | Pending | Phase 3 | Font compatibility |
| CFG-003 | Zsh aliases | Zsh config | Pending | Phase 3 | Validate commands |
| APP-001 | Browser installation | Package list | Pending | Phase 6 | Cross-distro mapping |
| OPT-001 | System cleanup | Script | Pending | Phase 7 | Safety review |

Use statuses:

- Discovered
- Planned
- Implemented
- Tested
- Verified
- Partially Supported
- Unsupported
- Deferred
- Removed

A feature must never disappear from the registry.

If a feature is removed or replaced:

- Record why.
- Record the replacement.
- Document the migration.
- Update tests.
- Never silently delete its record.

Every development phase must update the registry.

At the end of every phase, compare the feature registry against the original ArCoN inventory.

This prevents feature loss.

---

# 5. VERSIONED DEVELOPMENT

Develop FAI_LinOP progressively using semantic versioning.

Use milestone versions such as:

- v0.1.0 — Project foundation
- v0.2.0 — Distribution detection and package management
- v0.3.0 — Configuration migration and personal profile
- v0.4.0 — Terminal and shell
- v0.5.0 — Desktop customization
- v0.6.0 — Application selection and installation
- v0.7.0 — Gaming and cybersecurity modules
- v0.8.0 — Optimization and debloat
- v0.9.0 — Integration, compatibility and recovery testing
- v1.0.0 — Stable release

Versions are milestone targets, not permission to skip features.

If a milestone cannot be completed:

- Do not mark it complete.
- Document blockers.
- Keep the incomplete status.
- Do not move dependent functionality into a falsely completed milestone.

Each milestone must include:

- Implemented features
- Updated feature registry
- Updated documentation
- Automated tests
- Test results
- Known limitations
- Compatibility information
- Migration notes where needed

If Git is available and configured, create a local commit at each completed milestone.

Do not push to remote repositories unless explicitly instructed.

Never commit secrets, tokens, credentials, personal data, or generated system logs.

---

# 6. DEVELOPMENT PHASES

Follow these phases in order.

Do not skip phases.

Do not begin a dependent phase until its prerequisites are satisfied.

---

## PHASE 0 — AUDIT AND PLANNING

Version target: v0.0.x

Tasks:

1. Verify the FAI_LinOP repository root.
2. Verify ArCoN is a separate repository.
3. Confirm ArCoN is read-only.
4. Inspect the complete ArCoN source.
5. Inventory all features.
6. Identify Arch-specific code.
7. Identify portable configurations.
8. Identify desktop-specific configurations.
9. Identify hardware-specific configurations.
10. Identify destructive operations.
11. Identify missing dependencies.
12. Create the feature registry.
13. Create migration matrix.
14. Create architecture documentation.
15. Create development roadmap.
16. Create compatibility matrix.

Deliverables:

- Complete source audit
- Complete feature registry
- Migration matrix
- Architecture design
- Phase roadmap
- Initial FAI_LinOP structure

Do not skip source files simply because they appear unimportant.

---

## PHASE 1 — CORE FOUNDATION

Version target: v0.1.0

Create the core application foundation.

Use Python 3.

Recommended architecture:

```text
FAI_LinOP/
├── main.py
├── pyproject.toml
├── requirements.txt
├── install.sh
├── README.md
├── CHANGELOG.md
├── LICENSE
│
├── fai_linop/
│   ├── core/
│   │   ├── application.py
│   │   ├── orchestrator.py
│   │   ├── configuration.py
│   │   ├── logger.py
│   │   ├── state_manager.py
│   │   ├── feature_registry.py
│   │   └── exceptions.py
│   │
│   ├── models/
│   ├── interfaces/
│   ├── services/
│   ├── modules/
│   ├── detection/
│   ├── adapters/
│   ├── ui/
│   └── utils/
│
├── configs/
├── packages/
├── profiles/
├── tests/
├── docs/
└── assets/
```

Adjust the structure if necessary.

Requirements:

- OOP architecture
- Clean separation of responsibilities
- Type hints
- Structured logging
- Configuration management
- Exception handling
- State management
- Module registration
- Dependency injection
- Command execution abstraction
- Testable architecture

Create a base module interface.

Example:

```python
class BaseModule:
    name: str
    description: str

    def detect(self):
        pass

    def validate(self):
        pass

    def plan(self):
        pass

    def execute(self):
        pass

    def rollback(self):
        pass
```

Do not blindly use this exact interface if a better design is justified.

All modules should follow a consistent lifecycle.

Implement:

- Application initialization
- Module discovery
- Module registration
- Configuration loading
- Logging
- State tracking
- Dry-run infrastructure
- Basic CLI
- Error handling

At this stage, do not perform real system modifications.

### Phase completion gate

Before proceeding:

- Unit tests pass.
- CLI starts.
- Dry-run works.
- Logging works.
- State management works.
- No system modification occurs without explicit execution.
- Documentation is updated.

---

## PHASE 2 — SYSTEM AND DISTRIBUTION DETECTION

Version target: v0.2.0

Implement reliable detection.

Read:

```text
/etc/os-release
```

Detect:

- Distribution ID
- ID_LIKE
- Distribution name
- Version
- Architecture
- Kernel
- Package manager
- Desktop environment
- Session type
- Display server
- CPU
- GPU
- Memory
- Storage
- Connected monitors

Supported initial distributions:

- Arch
- Ubuntu
- Debian
- Fedora

Create interfaces:

```text
SystemDetector
DistributionDetector
DesktopEnvironmentDetector
HardwareDetector
GPUDetector
MonitorDetector
SessionDetector
```

Do not use fragile distro-name string matching.

Use actual system information and validation.

Handle:

- Derivatives
- Unknown distributions
- Minimal installations
- Containers
- Virtual machines
- Missing utilities
- Permission errors

Unknown systems must not crash the program.

Display a compatibility report.

---

## PHASE 3 — PACKAGE MANAGER ABSTRACTION

Version target: v0.2.x

Create an abstract package manager interface.

Required functionality:

- Repository update
- Package installation
- Package removal
- Package existence check
- Installed package check
- Package search
- Upgrade
- Cache cleanup
- Package information
- Dependency impact when available

Implement:

### Arch

- pacman
- Optional yay
- Optional paru

### Debian

- apt

### Ubuntu

- apt

### Fedora

- dnf

Create distribution package mappings.

Use structured package definitions rather than scattered hardcoded names.

Example:

```yaml
packages:
  git:
    arch: git
    debian: git
    ubuntu: git
    fedora: git

  terminator:
    arch: terminator
    debian: terminator
    ubuntu: terminator
    fedora: terminator
```

Support package alternatives where names or availability differ.

A package may have:

- Multiple installation methods
- Optional status
- Unsupported status
- Alternative packages

Never assume a package exists.

Never silently substitute a different application.

### Repository rules

Third-party repositories must be isolated.

Examples:

- AUR
- PPA
- COPR
- External repositories

Never automatically add third-party repositories without informing the user.

Never assume the BlackArch repository is appropriate outside Arch.

---

## PHASE 4 — CONFIGURATION MIGRATION AND PERSONAL PROFILE

Version target: v0.3.0

Create a portable personal configuration profile.

The profile should contain:

- Keyboard shortcuts
- Terminal preferences
- Zsh preferences
- Themes
- Dark mode
- Wallpapers
- Applications
- Preferred utilities
- Display preferences
- Personal settings

Use a structured configuration format such as YAML.

Example:

```yaml
profile:
  name: personal

terminal:
  emulator: terminator
  font:
    family: JetBrains Mono
    size: 10
    fallback:
      - Noto Sans Mono
      - DejaVu Sans Mono

shell:
  default: zsh

theme:
  mode: dark

display:
  prefer_highest_refresh_rate: true
```

The profile must not contain hardcoded hardware assumptions.

Separate:

- Personal preferences
- Distribution-specific implementation
- Desktop-specific implementation
- Hardware-specific implementation

Migrate existing ArCoN settings.

Do not lose existing settings.

Do not copy Arch-specific configurations blindly.

Every migrated feature must be added to the registry and marked with its actual implementation and testing status.

---

## PHASE 5 — TERMINAL, FONTS AND ZSH

Version target: v0.4.0

This phase is a priority.

### Terminator

Migrate my existing Terminator configuration.

Preserve:

- Colors
- Transparency
- Palette
- Cursor
- Scrolling
- Window preferences
- Font size
- Terminal behavior

### Font compatibility

Implement a font management module.

Requirements:

- Detect installed fonts.
- Detect missing fonts.
- Install fonts through the correct package manager.
- Refresh Fontconfig.
- Verify font availability.
- Apply font settings only after verification.
- Use fallback fonts.
- Prevent missing glyphs.
- Support Turkish characters.
- Support Unicode.
- Support Nerd Fonts when needed.

Preferred fonts should be configurable.

Do not hardcode `Adwaita Mono` as the only font.

Possible font preferences:

- JetBrains Mono
- Noto Sans Mono
- DejaVu Sans Mono

Do not install all font families unnecessarily.

### Zsh

Migrate my existing Zsh setup.

Preserve:

- Aliases
- Functions
- Prompt
- Plugins
- Environment variables
- Shell behavior

Check command availability before enabling aliases and integrations.

Prevent duplicate configuration entries.

Backup existing files.

Never replace the user's `.zshrc` silently.

Provide a safe installation strategy.

---

## PHASE 6 — DESKTOP CUSTOMIZATION

Version target: v0.5.0

Create desktop adapters.

Initially support:

- Hyprland
- GNOME
- KDE Plasma
- XFCE

Provide generic fallback support.

### Keyboard shortcuts

Preserve my personal shortcuts.

Important example:

`Alt + W` → Close active window

Also migrate:

- Terminal shortcut
- File manager
- Application launcher
- Browser
- Workspace switching
- Window navigation
- Screenshot
- Volume
- Brightness
- Lock screen
- Logout

Implement a portable shortcut model and desktop-specific adapters.

Detect shortcut conflicts where possible.

Never overwrite conflicting user shortcuts without consent.

If an operation cannot be automated, provide an accurate manual instruction.

### Dark mode

Implement dark mode.

Detect desktop environment.

Apply dark mode using native mechanisms.

Examples:

- GNOME: gsettings
- KDE: native configuration
- XFCE: theme configuration
- Hyprland: GTK/Qt theme configuration

Support:

- GTK theme
- Icon theme
- Cursor theme
- Qt theme compatibility

Do not install conflicting theme systems.

### Themes

Migrate existing ArCoN themes.

Preserve their assets.

Do not remove wallpapers or themes.

Provide selectable themes.

### Monitor refresh rate

Implement automatic monitor detection.

Detect:

- Resolution
- Refresh rate
- Supported modes
- Monitor names
- Primary monitor
- Multi-monitor layout

Choose the highest suitable refresh rate supported by the actual monitor and current resolution.

Never hardcode my old monitor values.

Never assume 180Hz or 165Hz.

Use the correct method for:

- Wayland
- X11
- Hyprland
- GNOME
- KDE

Provide preview/confirmation and recovery instructions.

Never apply an unsupported display mode.

---

## PHASE 7 — APPLICATION SELECTION AND INSTALLATION

Version target: v0.6.0

Create an interactive application selection interface.

A terminal-based checklist is acceptable and should be the default if a graphical interface is unavailable.

Categories:

- Essential
- Office
- Development
- Cybersecurity
- Gaming
- Media and Editing
- Networking
- Virtualization
- Privacy
- System Utilities
- Remote Access
- Personal Applications

Allow:

- Category selection
- Individual selection
- Deselection
- Application descriptions
- Package availability
- Installation status
- Dependency review
- Installation plan
- Confirmation
- Installation progress
- Error reporting

The user must not be forced to install entire categories.

Applications must be defined declaratively.

For example:

```yaml
applications:
  - id: libreoffice
    name: LibreOffice
    category: office
    description: Office suite
    packages:
      arch:
        - libreoffice-fresh
      debian:
        - libreoffice
      ubuntu:
        - libreoffice
      fedora:
        - libreoffice
    optional: false
```

Validate package definitions.

Do not silently install unavailable packages.

---

## PHASE 8 — CYBERSECURITY AND GAMING

Version target: v0.7.0

### Cybersecurity

Create selectable categories:

- Network analysis
- Web testing
- OSINT
- Digital forensics
- Reverse engineering
- Defensive security
- System auditing
- Wireless security
- Password auditing

Migrate existing ArCoN tools.

Check availability per distribution.

Do not blindly add BlackArch repositories on other distributions.

Separate tools requiring external repositories.

### Gaming

Detect GPU:

- NVIDIA
- AMD
- Intel

Detect drivers.

Provide distro-aware installation.

Optional applications:

- Steam
- Lutris
- Heroic
- GameMode
- MangoHud
- Wine

Do not install GPU drivers without explicit user confirmation.

Never assume an Arch-specific driver package works on Fedora or Ubuntu.

Generate a compatibility report before installation.

---

## PHASE 9 — DEBLOAT AND OPTIMIZATION

Version target: v0.8.0

This phase must be safety-first.

### Debloat

Implement a safe package review system.

Allow users to inspect:

- Unused applications
- Optional applications
- Unwanted services
- Startup programs
- Optional packages

Never automatically remove critical components.

Protected components must include:

- Active kernel
- Package manager
- Networking
- Active desktop environment
- Display manager
- Active shell
- Current terminal
- System libraries
- Bootloader
- Essential system services

Use:

1. Scan
2. Analyze
3. Plan
4. Show dependency impact
5. Dry-run
6. User confirmation
7. Execution
8. Logging
9. Recovery

Never use broad destructive commands.

Never automatically remove packages merely because they appear unused.

### Optimization

Create optional optimization modules.

Categories:

- Safe
- Recommended
- Advanced
- Experimental

Possible features:

- SSD TRIM
- Cache cleanup
- Journal management
- Startup review
- Service review
- Power profiles
- Laptop power management
- System updates
- Network diagnostics
- Storage health
- Memory analysis

Every feature must explain:

- What it does
- Why it is useful
- Risks or side effects
- Whether it can be reversed

Avoid fake optimizations.

Do not disable services without understanding their purpose.

---

## PHASE 10 — BACKUP, RECOVERY AND RESUME

Version target: v0.8.x

Implement:

- Configuration backups
- Timestamped backups
- Permission preservation
- Backup verification
- Restore
- Rollback
- Resume after interruption

Track:

- Completed tasks
- Failed tasks
- Installed packages
- Configuration changes
- Pending tasks
- Current phase
- Current module

Do not rely on fragile line-number-based resume systems.

Resume must be safe and idempotent.

Repeated execution should not create duplicate configuration entries or unnecessarily reinstall software.

---

## PHASE 11 — INTEGRATION AND COMPATIBILITY TESTING

Version target: v0.9.0

Test the complete application.

Create automated tests for:

- Distribution detection
- Package mapping
- Package manager interfaces
- Desktop detection
- Hardware detection
- Font detection
- Configuration migration
- Backup and restore
- Keyboard shortcuts
- Monitor detection
- Debloat safety
- Resume
- Error handling
- Application selection

Use mocked system commands.

Do not perform actual system modifications in unit tests.

Run tests on supported environments when possible.

If a distribution is not available for testing:

- Clearly label it untested.
- Do not claim verified compatibility.
- Document expected compatibility.
- Provide manual testing instructions.

Create a compatibility matrix.

Example:

| Feature | Arch | Ubuntu | Debian | Fedora |
|---|---|---|---|---|
| Detection | Tested | Tested | Tested | Tested |
| Package manager | Tested | Tested | Tested | Tested |
| Terminator | Tested | Tested | Tested | Tested |
| Zsh | Tested | Tested | Tested | Tested |
| Dark mode | Tested | Partial | Partial | Tested |
| Shortcuts | Tested | Tested | Partial | Tested |
| Debloat | Tested | Tested | Tested | Tested |

Use actual test results.

Never fill this matrix with assumed success.

---

## PHASE 12 — STABLE RELEASE

Version target: v1.0.0

Before declaring stable:

- All required features have registry entries.
- All planned mandatory features are implemented.
- No known critical bugs remain.
- Safety tests pass.
- Supported distributions are documented.
- Installation is documented.
- Recovery is documented.
- Dry-run is functional.
- Configuration backups work.
- Feature registry is complete.
- README is accurate.
- No fake or placeholder features remain.

Create:

- CHANGELOG
- Release notes
- Installation guide
- Troubleshooting guide
- Compatibility matrix
- Architecture documentation

---

# 7. PROJECT ARCHITECTURE

Prefer a modular architecture similar to:

```text
FAI_LinOP/
├── main.py
├── pyproject.toml
├── requirements.txt
├── install.sh
│
├── fai_linop/
│   ├── core/
│   │   ├── application.py
│   │   ├── orchestrator.py
│   │   ├── configuration.py
│   │   ├── state_manager.py
│   │   ├── feature_registry.py
│   │   └── logger.py
│   │
│   ├── interfaces/
│   │   ├── package_manager.py
│   │   ├── desktop_adapter.py
│   │   └── module.py
│   │
│   ├── detection/
│   │   ├── distro.py
│   │   ├── desktop.py
│   │   ├── hardware.py
│   │   ├── gpu.py
│   │   ├── monitor.py
│   │   └── session.py
│   │
│   ├── package_managers/
│   │   ├── pacman.py
│   │   ├── apt.py
│   │   ├── dnf.py
│   │   └── mapping.py
│   │
│   ├── desktop_adapters/
│   │   ├── hyprland.py
│   │   ├── gnome.py
│   │   ├── kde.py
│   │   ├── xfce.py
│   │   └── generic.py
│   │
│   ├── modules/
│   │   ├── terminal/
│   │   ├── shell/
│   │   ├── fonts/
│   │   ├── shortcuts/
│   │   ├── themes/
│   │   ├── applications/
│   │   ├── gaming/
│   │   ├── cybersecurity/
│   │   ├── optimization/
│   │   └── debloat/
│   │
│   ├── ui/
│   │   ├── cli.py
│   │   ├── menu.py
│   │   ├── checklist.py
│   │   └── progress.py
│   │
│   └── utils/
│       ├── command_runner.py
│       ├── backup.py
│       ├── permissions.py
│       └── validation.py
│
├── configs/
├── profiles/
│   └── personal/
├── packages/
├── assets/
├── tests/
├── docs/
└── scripts/
```

You may change this architecture if a better design is justified.

Avoid excessive abstraction.

The architecture must remain practical and understandable.

---

# 8. INTERFACE AND USER EXPERIENCE

The main interface should display detected system information.

Example:

```text
FAI_LinOP

Operating System: Ubuntu
Version: Detected version
Desktop: GNOME
Session: Wayland
Package Manager: APT
GPU: Detected GPU
Monitors: Detected monitors

1. Personal Configuration
2. Applications
3. Terminal & Shell
4. Desktop Customization
5. Gaming
6. Cybersecurity
7. Optimization
8. Debloat
9. Backup & Restore
10. Compatibility Check
0. Exit
```

Users must be able to choose modules independently.

Use a clean TUI.

Avoid unnecessary visual complexity.

The application must work over SSH and on minimal systems.

---

# 9. COMMAND EXECUTION AND SECURITY

System commands must be executed safely.

Prefer:

```python
subprocess.run(
    ["command", "argument1", "argument2"],
    check=False,
)
```

Avoid unsafe shell string construction.

Requirements:

- Command validation
- Error handling
- Exit code handling
- Logging
- Timeout support
- Dry-run support
- Sudo only when required
- No password storage
- No shell injection
- No blind execution of downloaded scripts
- No untrusted code execution

Never automatically execute external installation scripts without explicit user approval.

Never expose secrets in logs.

---

# 10. TESTING RULES

Use a proper testing framework.

Tests must be isolated.

Mock:

- Package managers
- System commands
- Sudo
- Filesystem operations where necessary
- Desktop configuration tools
- Hardware detection

Unit tests must not modify the real operating system.

Provide:

```bash
python3 main.py --dry-run
```

Provide:

```bash
python3 main.py --check
```

Provide:

```bash
python3 -m pytest
```

Also implement a compatibility diagnostic mode.

---

# 11. FEATURE COMPLETENESS RULE

At the end of EVERY phase:

1. Review the feature registry.
2. Compare it with the original ArCoN audit.
3. Verify all features assigned to the phase.
4. Verify previous phase features still work.
5. Run regression tests.
6. Update documentation.
7. Update compatibility matrix.
8. Record known limitations.
9. Create the milestone report.
10. Only then proceed.

Do not use a phase completion report as a substitute for actual implementation.

A feature is only considered complete when:

- Its code exists.
- It is integrated.
- It has tests.
- Tests pass.
- Its documentation exists.
- Its registry status is updated.

If a feature is only partially implemented, mark it as partial.

---

# 12. HOW TO WORK AUTONOMOUSLY

You may work autonomously within the defined development phases.

Do not ask me for permission for ordinary implementation decisions.

Use reasonable engineering judgment.

However, do not perform dangerous real-world system changes during development.

Do not install packages on my host system as part of development.

Do not modify my operating system.

Do not modify ArCoN.

Do not push code to remote repositories.

Do not delete user data.

When a design decision is uncertain:

1. Inspect the existing implementation.
2. Prefer preserving user functionality.
3. Prefer safer behavior.
4. Prefer portable solutions.
5. Document the decision.

If you encounter a blocker, do not skip the affected feature.

Record the blocker and continue with independent tasks where possible.

Never report a feature as completed if it is not.

---

# 13. INITIAL EXECUTION INSTRUCTIONS

Start with PHASE 0.

Do the following immediately:

1. Identify the current working directory.
2. Confirm that it is the FAI_LinOP repository.
3. Identify the accessible ArCoN repository.
4. Verify that ArCoN will remain read-only.
5. Inspect the complete source project.
6. Generate the feature inventory.
7. Create the project audit.
8. Create the feature registry.
9. Create the migration matrix.
10. Create the architecture document.
11. Create the development roadmap.
12. Present the phase plan and discovered risks.

Do not implement the entire application immediately.

Finish Phase 0 properly.

After Phase 0, begin Phase 1 only after the audit and architecture are complete.

Continue sequentially through the milestones, respecting phase completion gates.

At the end of every milestone, provide a concise report containing:

- Version
- Phase completed
- Features implemented
- Files created or modified
- Tests executed
- Test results
- Features carried forward
- Known issues
- Next milestone

The final goal is a complete, maintainable, safe, cross-distribution Linux configuration framework that preserves the functionality and personal preferences of the original ArCoN project without being limited to Arch Linux.
