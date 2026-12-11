#!/usr/bin/env python3
"""SessionStart: print the general rules, where the scripts are, and a warning
if the installed plugin is old."""
import os
import sys

HOOKS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HOOKS)


def profile_path():
    return os.environ.get("NOD_PROFILE") or os.path.join(os.path.expanduser("~"), ".config", "nod", "profile.md")


def print_profile():
    """Print the user profile, or tell the agent to offer setup."""
    path = profile_path()
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read().strip()
    except OSError:
        text = ""
    if text:
        print("\n--- user profile (%s); its personal rules apply like the rules above ---" % path)
        print(text)
        print("--- end of user profile ---")
    else:
        print("\nNo user profile at %s. If the project instructions hold a `nod profile` block, use it. "
              "Otherwise, in your first reply offer the skill `nod:setup` (name, language, level, personal rules, "
              "nod service address) before other work; until then talk in the language the user writes in, "
              "in plain words." % path)


def main():
    root = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(HOOKS)
    projects = (os.environ.get("CLAUDE_CODE_PROJECTS_SESSION") == "1"
                or os.environ.get("CLAUDE_CODE_ENTRYPOINT") == "remote_projects")
    t3 = bool(os.environ.get("T3CODE_THREAD_ID"))
    rules = "PROJECTS.md" if projects else "T3.md" if t3 else "RULES.md"
    with open(os.path.join(root, "rules", rules), encoding="utf-8") as f:
        sys.stdout.write(f.read())
    print_profile()
    print("\nnod scripts: %s/scripts (run as: python3 <that dir>/kit-status ...; on Windows "
          "python or py -3)" % root)
    sys.stdout.flush()
    try:
        import version_check
        version_check.main()
    except BaseException:  # no network etc.: the rules are already printed
        pass


if __name__ == "__main__":
    main()
